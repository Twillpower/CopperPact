"""Match regulator and passive candidates against live catalog and schematic symbols."""
from datetime import datetime, timezone
from decimal import Decimal
import re

from .catalog import BYPASS, OBSERVED
from .contract import digest
from .datasheets import CONNECTORS, check_connectors
from .library import Project, complete, search, symbol_shapes
from .logic_manual import ti_pages
from .modules import evidence
from .regulator import FAMILY, ORDER, feedback, manual
from .sheet import prepare, design_check, ensure


def connectors():
    return [dict(code=CONNECTORS["screw",2][0], ports=[net,"GND"]) for net in ("VIN","VOUT")]


def matched(row, candidate):
    return complete(row) and all(row.get(k) == candidate.get(k) for k in
                                 ("name","symbol","device","footprint","code"))


def select_chip(project, data, excluded):
    candidates = [c for c in search(project,FAMILY) if str(c.get("brand")).startswith("TI(")
                  and ORDER.fullmatch(c.get("mpn") or "") and c["mpn"] in data["orders"]
                  and str(c.get("package")).startswith("SOT-89") and c.get("name")==c["mpn"]
                  and re.fullmatch(r"C[1-9]\d{0,10}",c.get("code") or "")]
    candidates.sort(key=lambda c:(len(c["mpn"]),c["mpn"],c["code"]))
    ensure(candidates,"无同时符合手册和实测封装要求的订货号")
    rows = project.query([c["code"] for c in candidates])
    ensure(len(rows)==len(candidates), "库详情数量不符")
    for c,row in zip(candidates,rows):
        if matched(row,c) and len(row["pins"])==3 and labels(row)==data["pins"]:
            return c,row
        excluded.append(dict(code=c["code"],mpn=c["mpn"],reason="封装焊盘、器件身份或引脚未能一一核对"))
    raise ValueError("没有与手册引脚和封装相符的可用器件")


def labels(row):
    names = {"ADJ":"ADJUSTMENT","OUT":"OUTPUT","IN":"INPUT"}
    return {n:names.get(r,r) for n,r in row["pins"]}


def passive(project, name, package, brand):
    rows = [c for c in search(project,name) if c.get("mpn")==name==c.get("name")
            and c.get("package")==package and str(c.get("brand")).startswith(brand+"(")
            and re.fullmatch(r"C[1-9]\d{0,10}",c.get("code") or "")]
    ensure(len(rows)==1, "未找到唯一的候选 " + name)
    return rows[0]


def resistor(project, ohms, power, vin):
    # UNI-ROYAL 0603 F. Three significant digits and a decimal exponent.
    ensure(type(ohms) is int and 100<=ohms<1000, "超出已核实的阻值编码")
    item = passive(project,f"0603WAF{ohms}0T5E","R0603","UNI-ROYAL")
    desc = item["description"]
    def value(key, unit):
        hits = re.findall(r"(?:^|;)"+key+r":(\d+)"+unit+";",desc)
        ensure(len(hits)==1, "缺少电阻参数 " + key)
        return int(hits[0])
    rating = value("功率","mW")
    ensure("精度:±1%;" in desc,
           "电阻精度不符")
    ensure(value("阻值","Ω")==ohms and rating>=2*power and
           value("(?:最大)?工作电压","V")*1000>=vin, "电阻值、额定电压或功率余量不足")
    return dict(item,ohms=ohms,rating_mw=rating)


def capacitor(project, nf, peak_mv):
    # CL10B series. The three-digit capacitance code is expressed in pF.
    ensure(type(nf) is int and 1 <= nf <= 10000, "旁路容值超出范围")
    pf = str(nf*1000)
    ensure(not pf[2:].strip("0"), "旁路容值无法精确编码")
    name = f"CL10B{pf[:2]}{len(pf)-2}KA8NNNC"
    item = passive(project,name,"C0603","SAMSUNG")
    desc = item["description"]
    match = re.findall(r"(?:^|;)容值:(\d+(?:\.\d+)?)([unp])F;",desc)
    ensure(len(match)==1 and Decimal(match[0][0])*{"p":1,"n":1000,"u":1000000}[match[0][1]]==nf*1000
           and "额定电压:25V;" in desc and "温度系数:X7R;" in desc and "精度:±10%;" in desc
           and 0 < peak_mv < 25000, "输出电容容值、介质、精度或耐压不符")
    return item


def research(spec, upper=None):
    pages, source = ti_pages(FAMILY)
    data = dict(manual(pages), **source)
    calc = feedback(spec,data,upper)
    cap = evidence(BYPASS,["1","2"])
    ensure(cap["nf"]==data["caps_nf"][0] and spec["in_mv"] <= cap["mv"][1],
           "手册与已审核的输入电容参数不符")
    excluded = []
    project = Project()
    version = project.initialize()
    with project.opened():
        chip,row = select_chip(project,data,excluded)
        parts = {"regulator":chip}
        for i,k in enumerate(("upper","lower")):
            parts[k] = resistor(project,calc[k],calc["resistor_mw"][i],spec["in_mv"])
        parts["cout"] = capacitor(project,data["caps_nf"][1],calc["range_mv"][1])
        codes = list(dict.fromkeys([p["code"] for p in parts.values()]+[BYPASS,connectors()[0]["code"]]))
        rows = [row,*project.query(codes[1:])]
    ensure([r.get("code") for r in rows] == codes and all(map(complete,rows)), "库符号不完整")
    report = dict(schema="copperpact.library.v1", bridge=version, rows=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    return parts, data, excluded, dict(report,sha256=digest(report))


def build(project_id, spec, proposal, provider, parts, data, excluded, report, upper=None):
    calc = feedback(spec,data,upper)
    ports = connectors()
    check_connectors([report],ports)
    rows = {r["code"]:r for r in report["rows"]}
    for k,item in parts.items():
        ensure(matched(rows[item["code"]],item), "器件详情与检索不一致 " + k)
    for k in ("upper","lower"):
        ensure(parts[k]["ohms"]==calc[k], "实测阻值与计算不符")
    known = next(r for r in OBSERVED["rows"] if r["code"]==BYPASS)
    ensure(matched(rows[BYPASS],known) and rows[BYPASS]["pins"]==known["pins"], "输入电容库身份不符")
    codes = {k:v["code"] for k,v in parts.items()}
    codes.update(cin=BYPASS,source=ports[0]["code"],sink=ports[1]["code"])
    ensure(set(codes.values())==rows.keys() and len(rows)==len(report["rows"]), "器件集合不符")
    bindings = {}
    for code,row in rows.items():
        pins = labels(row) if code==codes["regulator"] else dict(row["pins"])
        if code==codes["regulator"]:
            ensure(pins==data["pins"], "芯片物理脚位与手册不一致")
        else:
            ensure(pins=={"1":"1","2":"2"}, "无源件或端子脚序不符")
        raw = dict(row["pins"])
        bindings[code] = dict(name=row["name"],device=row["device"],footprint=row["footprint"],
                              roles=[raw[str(i+1)] for i in range(len(raw))])
    library = dict(schema="copperpact.bindings.v1",source=report["sha256"],parts=bindings)
    shapes = symbol_shapes([report],library)
    refs = dict(source="J1",sink="J2",regulator="U1",upper="R1",lower="R2",cin="C1",cout="C2")
    roles = {"ADJUSTMENT":"ADJ","OUTPUT":"VOUT","INPUT":"VIN"}
    physical = labels(rows[codes["regulator"]])
    links = dict(spec["connections"],source=ports[0]["ports"],sink=ports[1]["ports"],
                 regulator=[roles[physical[str(i)]] for i in range(1,4)])
    nets = {}
    for k,pins in links.items():
        for i,net in enumerate(pins,1):
            nets.setdefault(net,[]).append(f"{k}.{i}")
    # Independent application diagram vs the model's functional connections.
    expect = dict(source=["VIN","GND"],sink=["VOUT","GND"],cin=["VIN","GND"],cout=["VOUT","GND"],
                  upper=["VOUT","ADJ"],lower=["ADJ","GND"],
                  regulator=[roles[data["pins"][str(i)]] for i in range(1,4)])
    ensure(links==expect,"提议的外围网络与手册应用图或端子定义不符")
    study = dict(spec=spec,provider=provider,manual=data,selected=parts,excluded=excluded,calculation=calc,
                 proposal_sha256=digest(proposal),library=report["sha256"])
    source = f"TI {data['edition']} · PK p.{data['pages']['pins']} · Fig 7-1 · {digest(study)}"
    pins = {refs[k]:[codes[k],*v] for k,v in expect.items()}
    oracle = dict(schema="copperpact.expected.v1",project_id=project_id,source=source,pins=pins)
    layout = dict(sections=[["可调稳压", [["source","regulator","sink"],["cin","upper","lower","cout"]]]],
                  rails={"GND":"AnalogGround","VIN":"Power","VOUT":"Power"})
    design = dict(schema="copperpact.sheet.v2",name="可调稳压",project_id=project_id,source=digest(study),
                  parts={k:[refs[k],v] for k,v in codes.items()},nets=nets,nc=[],layout=layout)
    job = prepare(design,oracle,library,shapes=shapes)
    ensure(not design_check(job),"电源连接与独立逐脚预期不符")
    return job,study,dict(source=source,pins=pins)
