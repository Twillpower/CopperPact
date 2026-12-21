"""Cross-check ST STmite rectifiers against library pins and 25 °C table rows."""
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import re
from zipfile import ZipFile

from .ldo_index import fetch
from .library import search
from .logic_manual import read_pdf
from .sheet import ensure

# Reviewed PDF revisions, not a mapping from output voltage to a BOM.
DOCS = {
    "STPS1L30M":"91e129fb87d46e656f3ad5076d29b1415d2eead5da5e391f86c2182d4ac22aa7",
    "STPS1L40M":"7f2de138519578755ae88719ca11e71527bda97ea79aaf06e0de895ea3ceab0b",
}
PINS = {"1":"C","2":"A"}
ARCHIVE = "st_power_schottky_diodes_pspice_models_v6.zip"
ARCHIVE_SHA = "36169e895d25ae28c8b2cf6461de0a0da374c1f60d105dbfb8faee880ea76ca6"
LIB_SHA = "633fb9263215d27c308e42fa32be0577889347a388021460cf87ddfe9e4e7bad"
CARDS = {
    "STPS1L30M":"cec982e657a3227e4b00cc4e90c19f94d83a2f96b9f3f2073228a4e5d4ea0236",
    "STPS1L40M":"adb28818258de47d6a47640b927b7392bfeb94234a61eab45bf742687c7ac9dd",
}


def model(part,folder):
    """Load only one reviewed primitive. Never execute the downloaded library."""
    ensure(part in CARDS,"无已审查的 ST 整流器模型")
    url = "https://www.st.com.cn/resource/en/spice_model/"+ARCHIVE
    raw = fetch(folder,url,ARCHIVE,500000)
    ensure(sha256(raw).hexdigest()==ARCHIVE_SHA,"ST 模型包已变化")
    with ZipFile(BytesIO(raw)) as archive:
        entry = archive.getinfo("ST_POWER_SCHOTTKY_V10.LIB")
        ensure(entry.file_size==344529,"ST 模型库大小异常")
        lib = archive.read(entry)
    ensure(sha256(lib).hexdigest()==LIB_SHA,"ST 模型库已变化")
    rows = re.findall(rb"(?m)^\.MODEL "+part.encode("ascii")+rb" D [^\r\n]+\r\n(?:^\+[^\r\n]+\r\n)+",lib)
    ensure(len(rows)==1 and sha256(rows[0]).hexdigest()==CARDS[part],"ST 二极管模型不匹配")
    return rows[0],dict(part=part,url=url,version="10.0",archive=ARCHIVE_SHA,library=LIB_SHA,card=CARDS[part])


def parse(part,pages):
    ensure(part in DOCS and len(pages)==6 and "STMicroelectronics" in pages[-1],"ST 手册或版本不符")
    cover,static = [" ".join(p.split()) for p in pages[:2]]
    def one(page,expr):
        found = re.findall(expr,page)
        ensure(len(found)==1,"ST 参数缺失或不唯一 "+part)
        return found[0]
    ensure(part+" LOW DROP POWER SCHOTTKY RECTIFIER REV. 3" in cover and
           "C A STmite (DO216-AA)" in cover and
           "Table 2: Order Code Part Number Marking "+part+" " in cover and
           static.startswith(part+" 2/6") and "Table 5: Static Electrical Characteristics" in static,
           "ST 型号、订货号、封装或测试条件不符")
    amps,volts = one(cover,r"IF\(AV\) (\d+) A VRRM (\d+) V")
    ensure(volts==one(cover,r"VRRM Repetitive peak reverse voltage (\d+) V") and
           amps==one(cover,r"IF\(AV\) Average forward current Tc = 140°C δ = 0.5 (\d+) A"),
           "ST 最大额定值冲突")
    vf = one(static,r"Forward voltage drop Tj = 25°C IF = 1A [\d.]+ (\d+\.\d+) V")
    ir = one(static,r"Tj = 25°C VR = 20V [\d.]+ (\d+\.\d+) Tj")
    ensure("Reverse leakage current" in static and "VR = VRRM" in static and " mA " in static,
           "ST 反向漏电单位缺失")
    return dict(part=part,edition="Rev 3",pages=[1,2],package="DO216-AA",pins=PINS,
                rated_v=int(volts),avg_ma=int(amps)*1000,vf_mv=int(Decimal(vf)*1000),
                leak_ua=int(Decimal(ir)*1000))


def consult(part,folder):
    ensure(part in DOCS,"未核实的 ST 文件")
    name = part.lower()+".pdf"
    url = "https://www.st.com/resource/en/datasheet/"+name
    raw = fetch(folder,url,name,500000)
    check = sha256(raw).hexdigest()
    ensure(check==DOCS[part],"ST 资料已变化，请重新审核 "+part)
    return dict(parse(part,read_pdf(raw,ordered=False)),url=url,sha256=check)


def check(row,doc,spec,boost):
    ensure(doc["part"]==row.get("name")==row.get("mpn") and
           str(row.get("brand")).startswith("ST(") and re.fullmatch(r"C[1-9]\d{0,10}",row.get("code") or "")
           and str(row.get("package")).startswith("DO-216AA_") and doc["pins"]==PINS and
           doc["package"]=="DO216-AA" and doc["sha256"]==DOCS.get(doc["part"]),"整流器型号、引脚或封装不符")
    desc = (row.get("description") or "").split(";")
    for key,value in [("正向压降(Vf)",str(doc["vf_mv"])+"mV@1A"),
                      ("直流反向耐压(Vr)",str(doc["rated_v"])+"V"),("整流电流","1A")]:
        ensure([t for t in desc if t.startswith(key+":")]==[key+":"+value],"库与 ST 表格冲突 "+key)
    ensure(spec["ambient_c"]==25 and doc["rated_v"]*1000>=2*spec["out_mv"] and
           doc["avg_ma"]==1000 and doc["avg_ma"]>=max(boost["ilim_ma"]),"整流器耐压或额定电流不足")


def choose(project,spec,boost,folder):
    rows = search(project,"STPS1L")
    candidates = []
    for part in sorted(DOCS):
        found = [row for row in rows if row.get("mpn")==part and str(row.get("brand")).startswith("ST(")]
        if not found:
            continue
        ensure(len(found)==1,"ST 订货号存在多个库对象")
        doc = consult(part,folder)
        check(found[0],doc,spec,boost)
        candidates.append((doc,found[0]))
    key = spec["rectifier"]
    ensure(key in ("vf_mv","leak_ua") and candidates,"无可核对的 ST 整流器候选")
    candidates.sort(key=lambda pair:(pair[0][key],pair[0]["part"]))
    doc,item = candidates[0]
    return item,doc,[dict(mpn=d["part"],code=r["code"],vf_mv=d["vf_mv"],leak_ua=d["leak_ua"],
                          sha256=d["sha256"],url=d["url"],chosen=d==doc) for d,r in candidates]
