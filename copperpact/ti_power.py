"""Evidence from table headers, numeric rows and independently pinned TI releases."""
from hashlib import sha256
from http.client import HTTPException
from io import BytesIO
from pathlib import Path
import re
from urllib.request import build_opener
from zipfile import ZipFile, BadZipFile

from .datasheets import Direct
from .logic_manual import read_pdf
from .sheet import ensure

PDF = {
    "TPS61040": ("SLVS413L","279330d35424cc3bba166755f52de918d296eec19b290ad0f1e19e9161d3b11e"),
    "TLV755P": ("SBVS320D","45404def9a9117803716726ee36e84a4d53d93bc1e430b5c26859c97bc323438")}
# Pin the archive before decompressing and the model before giving it to SPICE.
MODELS = {
    "TPS61040": ("slvmda8","f3995cc63d1d5289e2d8a046b673c1e141bc89ede2c13abc6aed705b1cc9d6d2",
                 "46931743dcd57fc7f8fd9019399f69e3a848d71d6dc5c37d46222e9d730cf5c9"),
    "TLV75528P": ("sbvm828","00cb197b9672462db5b08e5db61bb8fbd5132ec988ae55e7a8ef54429cfe1b5e",
                  "dea9e0381af6b80cb78f5e69b92d087ba3263741bba1eac60e627f441054b99c"),
    "TLV75530P": ("sbvm833","2ed3a9d82bd2c44ad2624fefc8398afa7573b8d16c60091af3c8a81e724b58c3",
                  "d00b6b1c4c428e7a97ddc3182cafdda60e9a300f6200bcd1bf5bb692b4a5cd54"),
    "TLV75533P": ("sbvm831","2792e5695c960b7823bf63bb137a50e28abbce25979031886d901036fcadb0d6",
                  "965b1877f574dab28e6e0a3ee9098a75325cf104ddf7cd103fc6307c2a918d34")}


def asset(path, checksum, folder):
    url = "https://www.ti.com/lit/"+path
    try:
        if folder:
            with (Path(folder)/path.split("/")[-1]).open("rb") as f:
                raw = f.read(6000001)
        else:
            with build_opener(Direct()).open(url,timeout=35) as f:
                ensure(f.status==200 and f.geturl()==url,"厂商资料来源异常")
                raw = f.read(6000001)
    except (OSError,HTTPException) as exc:
        raise ValueError("厂商资料读取失败 "+path) from exc
    ensure(len(raw)<=6000000 and sha256(raw).hexdigest()==checksum,"厂商文件未审核或已变化 "+path)
    return raw,dict(url=url,sha256=checksum)


def supported(part):
    return part in MODELS or bool(re.fullmatch(r"TLV755(?:2[5-9]|[34]\d)P",part))


def extract(part,folder):
    if part not in MODELS:
        from .ldo_index import discover
        return discover(part,folder)
    key, archive, checksum = MODELS[part]
    raw, source = asset(f"mo/{key}/{key}.zip",archive,folder)
    try:
        with ZipFile(BytesIO(raw)) as z:
            entries = [e for e in z.infolist() if e.filename.lower().endswith(".lib")]
            ensure(len(entries)==1 and entries[0].file_size<=2000000,"厂商模型数量或大小异常")
            lib = z.read(entries[0])
    except BadZipFile as exc:
        raise ValueError("厂商模型压缩包异常") from exc
    ensure(sha256(lib).hexdigest()==checksum,"厂商模型内容不符")
    return lib,source


def model(part, folder):
    ensure(supported(part),"缺少匹配的厂商模型")
    lib,source = extract(part,folder)
    checksum = sha256(lib).hexdigest()
    boost = part=="TPS61040"
    ports = "EN FB SW VIN GND" if boost else "EN GND VIN VOUT NC"
    name = part+"_TRANS"
    headers = re.findall(rb"(?im)^\.subckt[ \t]+"+name.encode()+rb"[ \t]+([^\r\n]+)",lib)
    ensure(headers==[ports.encode()],"厂商子电路端口不符")
    if boost:
        ensure(lib.count(b"PARAMS: PARAMS:")==1,"模型兼容处理前提不符")
        lib = lib.replace(b"PARAMS: PARAMS:",b"PARAMS:")
    return lib,dict(source,part=part,name=name,ports=ports,original=checksum,
                    normalization="deduplicate PARAMS:" if boost else "none",runtime=sha256(lib).hexdigest())


class Tables:
    """Keep the PDF page for every field. Never resolve conflicts by first match."""
    def __init__(self, pages):
        self.pages = [" ".join(p.replace("μ","µ").replace("Ω","Ω").split()) for p in pages]
        self.evidence = {}

    def row(self, key, pattern, section=""):
        hits = [(i,m.groups()) for i,p in enumerate(self.pages,1) if section in p
                for m in re.finditer(pattern,p)]
        ensure(len({v for _,v in hits})==1,"手册字段缺失或冲突 "+key)
        self.evidence[key] = hits[0][0]
        return hits[0][1]

    def numbers(self,key,label,unit,count,section="Recommended Operating Conditions MIN"):
        cells = r" (\d+(?:\.\d+)?)"*count
        values = self.row(key,r"\b"+label+cells+" "+re.escape(unit)+r"\b",section)
        result = list(map(float,values))
        ensure(result[0]>0 and result==sorted(result),"手册数值次序异常 "+key)
        return result

    def pinout(self):
        header, = self.row("pins",r"Table \d+-\d+\. Pin Functions PIN TYPE\(\d+\) DESCRIPTION NAME "
                           r"((?:[A-Z]{3}(?:, [A-Z]{3})?(?: NO\.)? )+)(?=EN )")
        columns = re.findall(r"[A-Z]{3}(?:, [A-Z]{3})?",header)
        idx = [i for i,c in enumerate(columns) if "DBV" in c]
        ensure(len(idx)==1,"无法定位 DBV 引脚列")
        pattern = r"\b([A-Z]{2,6})"+r" (—|\d(?:, \d)?)"*len(columns)+r" (?:I|O|—) "
        pins = {}
        for row in re.findall(pattern,self.pages[self.evidence["pins"]-1]):
            n = row[idx[0]+1]
            if n!="—":
                ensure(n not in pins,"引脚列重复")
                pins[n] = row[0]
        ensure(set(pins)==set("12345") and len(set(pins.values()))==5,"DBV 引脚缺失")
        return pins


def parse(pages, part, aux_mv):
    boost = part=="TPS61040"
    family = part if boost else "TLV755P"
    edition = PDF[family][0]
    t = Tables(pages)
    ensure(family in t.pages[0] and edition in t.pages[0] and any("Texas Instruments" in p for p in t.pages[:3]),
           "手册封面或版本不符")
    order, = t.row("order",r"\b("+part+r"DBVR) Active Production SOT-23 \(DBV\) \| 5\b")
    data = dict(pins=t.pinout(),edition=edition,order=order,pages=t.evidence)
    section = "Recommended Operating Conditions"
    vin = t.numbers("vin","VIN Input voltage"+(" range" if boost else ""),"V",2,section)
    data["vin_mv"] = [round(v*1000) for v in vin]
    for key in ("Input","Output"):
        tag = "cin" if key=="Input" else "cout"
        values = t.numbers(tag,tag.upper()+" "+key+r" capacitor(?: \(1\))?","µF",
                           2 if not boost and tag=="cout" else 1,section)
        data[tag+"_nf"] = round(values[0]*1000)
    if boost:
        ref = t.numbers("feedback",r"VFB Feedback trip point voltage [\d.]+V ≤ VIN ≤ \d+V","V",3,"")
        data["fb_mv"] = [round(x*1000) for x in ref]
        data["ilim_ma"] = t.numbers("limit","ILIM MOSFET current limit "+part,"mA",3,"")
        data["l_uh"] = t.numbers("coil",r"L Inductor\(1\)","µH",2)
        lower,upper = t.row("divider",r"R2 of ≤(\d+)kΩ and a maximum value for R1 of ([\d.]+)MΩ")
        data.update(lower_max=int(lower)*1000,upper_max=round(float(upper)*1e6),
                    ff_pf=int(t.row("feedforward",r"use a (\d+)pF feedforward capacitor")[0]))
    else:
        data["max_ma"] = int(t.row("current",r"IOUT Output current 0 (\d+) mA",section)[0])
        band = "2.5V ≤ VOUT < 3.3V" if 2500<=aux_mv<3300 else "3.3V ≤ VOUT < 5.0V"
        data["drop_mv"] = int(t.row("dropout",re.escape(band)+r" \d+ (\d+) ",
                                    "VDO Dropout voltage IOUT = 500mA")[0])
    return data


def consult(part, aux_mv, folder):
    ensure(part=="TPS61040" or (aux_mv%100==0 and part==f"TLV755{aux_mv//100}P"),"固定档位与需求不符")
    family = part if part=="TPS61040" else "TLV755P"
    raw, source = asset("ds/symlink/"+family.lower()+".pdf",PDF[family][1],folder)
    data = parse(read_pdf(raw,ordered=False),part,aux_mv)
    lib, info = model(part,folder)
    return dict(data,**source,model=info),lib
