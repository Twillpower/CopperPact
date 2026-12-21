"""Lookup within a qualified TI family. Never execute a catalog link or arbitrary SPICE."""
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import re
from urllib.request import build_opener
from zipfile import BadZipFile, ZipFile

from .datasheets import Direct
from .sheet import ensure

INDEX = "https://www.ti.com/product/TLV755P"
# Same reviewed structure across fixed-output variants. Only the part token
# and the verified FB divider may differ. Run the original bytes unchanged.
STRUCTURE = "3100921731fb04adbc872b071ec88ed51535ca9de4a6510317d692c3ef54c874"


class Catalog(HTMLParser):
    def __init__(self, part):
        super().__init__()
        self.title = part+" Unencrypted PSpice Transient Model"
        self.keys = set()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag=="a" and fields.get("data-navtitle")==self.title:
            match = re.fullmatch(r"https://www\.ti\.com/lit/zip/(SBVM\d{3})",fields.get("href") or "")
            ensure(len(fields)==len(attrs) and match,"厂商索引模型链接异常")
            self.keys.add(match[1].lower())

    def resolve(self, raw):
        self.feed(raw.decode("utf8"))
        self.close()
        ensure(len(self.keys)==1,"厂商索引未唯一匹配未加密模型")
        return next(iter(self.keys))


def fetch(folder, url, file, limit):
    try:
        if folder:
            with (Path(folder)/file).open("rb") as stream:
                data = stream.read(limit+1)
        else:
            with build_opener(Direct()).open(url,timeout=35) as stream:
                ensure(stream.status==200 and stream.geturl()==url,"厂商资料地址异常")
                data = stream.read(limit+1)
    except OSError as exc:
        raise ValueError("无法读取厂商索引或模型 "+file) from exc
    ensure(0<len(data)<=limit,"厂商索引或模型大小异常")
    return data


def qualify(lib,part):
    ensure(re.fullmatch(r"TLV755[234]\dP",part),"不支持的固定输出系列")
    # R3 = 360k, Vref = 600 mV. Verify the exact R4 text before
    # normalizing a comparison copy. R3, Vref and all directives stay pinned.
    mv = int(part[6:8])*100
    ensure(2500<=mv<5000,"未审核该压差档")
    hundredths = (mv-600)*360//6000
    value = f"{hundredths//100}.{hundredths%100:02d}MEG".encode()
    check = lib.replace(part.encode(),b"PART")
    check,count = re.subn(rb"(?m)^R_R4 +FB VOUT +"+re.escape(value)+b" ",b"R4 ",check)
    ensure(count==1 and sha256(check).hexdigest()==STRUCTURE,"固定输出分压或模型结构未通过核验")
    return mv


def discover(part,folder):
    raw = fetch(folder,INDEX,"TLV755P.html",2000000)
    key = Catalog(part).resolve(raw)
    url = f"https://www.ti.com/lit/mo/{key}/{key}.zip"
    archive = fetch(folder,url,key+".zip",100000)
    try:
        with ZipFile(BytesIO(archive)) as z:
            entries = z.infolist()
            ensure(len(entries)==1 and entries[0].filename==part+"_TRANS.lib"
                   and entries[0].file_size<50000,"型号或压缩包内容异常")
            lib = z.read(entries[0])
    except (BadZipFile,RuntimeError) as exc:
        raise ValueError("无法读取厂商模型") from exc
    mv = qualify(lib,part)
    return lib,dict(index=INDEX,index_sha256=sha256(raw).hexdigest(),url=url,
                    sha256=sha256(archive).hexdigest(),structure=STRUCTURE,divider_mv=mv)
