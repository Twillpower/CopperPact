"""Discover TI model links by title. Only reviewed, port-checked archives may run."""
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import re
from urllib.request import build_opener
from zipfile import ZipFile

from .datasheets import Direct
from .logic_manual import read_pdf
from .part_review import parse
from .sheet import ensure
from .ti_power import Tables, asset
from .ti_releases import ARCHIVES, PDF


class Listing(HTMLParser):
    def __init__(self):
        super().__init__()
        self.documents = set()
        self.models = set()

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        row = dict(attrs)
        href = row.get("href") or ""
        doc = re.fullmatch(r"https://www\.ti\.com/lit/gpn/([A-Z0-9]+)", href)
        if doc:
            self.documents.add(doc[1])
        arc = re.fullmatch(r"https://www\.ti\.com/lit/zip/([A-Z0-9]{5,12})", href)
        title = re.fullmatch(r"([A-Z0-9]+) Unencrypted PSpice (?:Transient )?Model",
                             row.get("data-navtitle") or "", re.I)
        if arc and title:
            self.models.add((title[1].upper(),arc[1].lower()))


def discover(family, folder):
    ensure(family in PDF, "系列尚未审核")
    url = "https://www.ti.com/product/"+family
    if folder:
        with (Path(folder)/(family.lower()+".html")).open("rb") as f:
            raw = f.read(2000001)
    else:
        with build_opener(Direct()).open(url, timeout=25) as f:
            ensure(f.status == 200 and f.geturl() == url, "产品页来源异常")
            raw = f.read(2000001)
    ensure(len(raw)<=2000000, "产品页超过大小上限")
    page = Listing()
    page.feed(raw.decode("utf8"))
    page.close()
    ensure(family in page.documents and page.models, "没有匹配的手册或未加密模型")
    pdf, source = asset("ds/symlink/"+family.lower()+".pdf", PDF[family], folder)
    pages = read_pdf(pdf, ordered=False)
    return pages, page.models, dict(source, product=url, index_sha256=sha256(raw).hexdigest())


def distinct_helpers(raw):
    """Reviewed TLV757 libraries repeat two helpers using alternate diode units."""
    def canonical(block):
        lines = [s.strip() for s in block.lower().splitlines() if not s.startswith(b"*")]
        text = b"\n".join(lines).replace(b"\n+",b" ")
        # Compare the two encodings only for the reviewed diode .model lines.
        text = re.sub(rb"(?m)^(\.model (?:dd1|d_d1) d)\( *(.*?) *\)$",rb"\1 \2",text)
        return [s.split() for s in text.replace(b"tt=10p",b"tt=1e-011").replace(
            b"is=1e-15",b"is=1e-015").replace(b"n=.1",b"n=0.1").splitlines()]

    for key in (b"d_d1",b"srlatchrhp_basic_gen"):
        entries = list(re.finditer(rb"(?ims)^\.subckt[ \t]+"+key+rb"\b.*?^\.ends[^\r\n]*",raw))
        ensure(len(entries)==2 and canonical(entries[0][0])==canonical(entries[1][0]),
               "厂商子电路定义冲突")
        raw = raw[:entries[1].start()]+raw[entries[1].end():]
    return raw


def model(models, device, folder, *, supervisor=False):
    ids = [key for part,key in models if part==device]
    ensure(len(ids)==1 and ids[0] in ARCHIVES, "模型缺失、未审核或不唯一 "+device)
    key = ids[0]
    archive, checksum = ARCHIVES[key]
    blob, source = asset(f"mo/{key}/{key}.zip", archive, folder)
    with ZipFile(BytesIO(blob)) as z:
        libs = [e for e in z.infolist() if e.filename.lower().endswith(".lib")]
        ensure(len(libs)==1 and libs[0].file_size<=200000, "未知的模型归档格式")
        raw = z.read(libs[0])
    ensure(sha256(raw).hexdigest()==checksum and b"$CDNENC" not in raw, "模型内容未审核")
    name = ("TLV803E" if supervisor else device)+"_TRANS"
    headers = re.findall(rb"(?im)^\.subckt[ \t]+"+name.encode()+rb"[ \t]+([^\r\n]+)",raw)
    ensure(len(headers)==1,"子电路名有冲突")
    ports = headers[0].decode("ascii").split()
    normalization = "none"
    if supervisor:
        ensure(device=="TLV803EA29DBZ" and ports==["GND","RESET_N","VDD"], "复位器端口不符")
        # This internal timer shunt is driven by a binary logic gate. The
        # PSpice translator leaves it open in ngspice 47. Preserve Ron/Roff
        # and both transition points using the native hysteretic switch.
        original = b"_S6 VSWITCH Roff=100e6 Ron=1f Voff=0.2 Von=0.8"
        replacement = b"_S6 SW Roff=100e6 Ron=1f Vt=0.5 Vh=0.3"
        ensure(raw.count(original)==1, "内部开关版本不匹配")
        raw = raw.replace(original,replacement)
        normalization = "S6 VSWITCH to SW (0.2/0.8 V), binary drive"
    else:
        if device.startswith("TLV757"):
            raw = distinct_helpers(raw)
            normalization = "remove equivalent duplicate D_D1 and SRLATCHRHP_BASIC_GEN"
        ensure(ports in (["EN","IN","OUT","GND"], ["EN","IN","NC","OUT","GND"],
                         ["EN","GND","VIN","VOUT","NC"]), "稳压器端口不符")
    return raw, dict(source, name=name, ports=ports, original=checksum, normalization=normalization,
                     runtime=sha256(raw).hexdigest())


def regulator(bundle, family, order, mv, folder):
    pages, models, source = bundle
    r = parse(pages,family,"DBV",order)
    ensure(order.endswith("DBVR") and order[:-4]==family[:-1]+str(mv//100)+"P"
           and mv%100==0 and 1800<=mv<3300, "无法确证固定电压")
    t = Tables(pages)
    low,high = ("1.8","2.5") if mv<2500 else ("2.5","3.3")
    if family=="TLV733P":
        drop, = t.row("drop",re.escape(low+" V ≤VOUT < "+high+" V, –40°C ≤TJ ≤125°C ")+r"(\d+) ","VDO Dropout")
        hi,lo = t.row("enable",r"VEN\(HI\) EN pin high voltage \(enabled\) ([\d.]+) V "
                      r"VEN\(LO\) EN pin low voltage \(disabled\) ([\d.]+) V")
        t.row("capacitor",r"CIN = COUT = (1) µF","Electrical Characteristics At")
    else:
        drop, = t.row("drop",re.escape(low+"V ≤ VOUT < "+high+"V ")+r"(\d+) "+re.escape(low+"V"),"VDO Dropout")
        hi,lo = t.row("enable",r"VHI EN pin high voltage \(enabled\) ([\d.]+) V VLO EN pin low voltage \(enabled\) ([\d.]+) V")
        t.row("capacitor",r"COUT Output capacitor (1) 200 µF")
    raw, info = model(models,order[:-4],folder)
    return dict(source, family=family, order=order, edition=r["edition"], vin_mv=r["vin_mv"],
                max_ma=r["max_output_ma"], drop_mv=int(drop), hi=float(hi), lo=float(lo),
                pages=dict(r["pages"],order=r["active_order_pages"][order],**t.evidence),
                pins=r["numbered_pins"], model=info), raw


def supervisor(bundle, folder):
    pages, models, source = bundle
    t = Tables(pages)
    edition, = t.row("edition",r"TLV803E, TLV809E, TLV810E (SLV\w+) –")
    order,delay,threshold = t.row("variant",r"(\w+) is open-drain, active-low, (\d+) ms reset delay, "
                                  r"([\d.]+) V threshold voltage, Pin 1 = GND, SOT23-3 pin package")
    t.row("order",rf"\b({order}) Active Production SOT-23 \(DBZ\) \| 3 ")
    gnd,rst,vdd = t.row("pins",r"NAME DCK, DBZ DBZ \(V PINOUT\) DBZ \(R PINOUT\) DPW GND (\d) 3 2 4 — "
                        r"Ground RESET (\d) 1 1 1 O Active-low.*?VDD (\d) 2 3 5 I Input supply")
    t.row("limits",r"VDD Input supply voltage (1.7) 6 V VIT– Input threshold voltage accuracy .*?–2 0.5 2 % "
          r"VHYS Hysteresis voltage Hysteresis from VIT– 0.9 1.2 1.5 %")
    t.row("sink",r"TLV803E \(Open-Drain Active-Low\).*?IOUT\(Sink\) = (500) µA 300 mV")
    t.row("timing",r"Reset time delay variant A \(2\) (130) 200 270 ms")
    raw, info = model(models,order[:-1],folder,supervisor=True)
    return dict(source, family="TLV803E", order=order, edition=edition, pages=t.evidence,
                pins={gnd:"GND",rst:"RESET#",vdd:"VDD"}, delay_ms=int(delay),
                threshold_mv=round(float(threshold)*1000), model=info), raw
