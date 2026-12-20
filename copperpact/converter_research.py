"""Discover adjustable converters, derive passives and compile checked physical nets."""
from datetime import datetime, timezone
import re

from .buck import manual, tune
from .contract import digest
from .datasheets import check_connectors
from .library import Project, complete, search, symbol_shapes
from .logic_manual import ti_pages
from .power_research import connectors, matched, passive
from .sheet import prepare, design_check, ensure
from .topologies import compare, screen

# Sunlord SWPA series tables. DCR maximum, conservative Isat and Irms (not typical).
COILS = {
    "SWPA4018S2R2MT":(2.2,59,2700,1650),
    "SWPA4030S2R2NT":(2.2,39,4900,2950),
    "SWPA5040S2R2NT":(2.2,25,4900,3800)}
COIL_SOURCE = "https://datasheet.lcsc.com/datasheet/pdf/dc27f0913034a1bfb18554ababd47a88.pdf"


def discover(project, spec, *, read=None):
    rows = search(project,"TLV625")
    matches,excluded = [],[]
    for row in rows:
        mpn = row.get("mpn") or ""
        if not (str(row.get("brand")).startswith("TI(") and
                row.get("name")==mpn and str(row.get("package")).startswith("SOT-23-5")
                and re.fullmatch(r"C[1-9]\d{0,10}",row.get("code") or "")):
            continue
        model = re.fullmatch(r"(TLV625\d{2})DBV[RT]",mpn)
        desc = row.get("description") or ""
        limit = re.search(r"输出电流:([\d.]+)A;",desc)
        if not model or not limit or "降压型;" not in desc or "输出类型:可调;" not in desc:
            excluded.append(dict(mpn=mpn,reason="完整订货后缀或可调降压规格缺失"))
            continue
        matches.append((float(limit[1]),mpn,model[1],row))
    ensure(matches,"没有符合初筛条件的降压器")
    ranked = sorted(matches,key=lambda x:(-x[0],x[1],x[3]["code"]))
    trace = [dict(mpn=name,code=item["code"],max_ma=round(a*1000)) for a,name,_,item in ranked]
    manuals = {}
    for a,name,family,item in ranked:
        if a*1000 < spec["load_ma"] or family not in ("TLV62569",):
            excluded.append(dict(mpn=name,reason="电流不足或手册版式未审核"))
            continue
        if family not in manuals:
            pages,source = (read or ti_pages)(family)
            manuals[family] = dict(manual(pages,family),**source)
        data = manuals[family]
        if name in data["orders"] and data["max_ma"]==round(a*1000):
            row, = project.query([item["code"]])
            if matched(row,item) and dict(row["pins"])==data["pins"]:
                return item,row,data,trace,excluded
        excluded.append(dict(mpn=name,reason="在产项、额定电流或五脚定义不符"))
    raise ValueError("没有同时匹配系统库与手册的降压器")


def inductor(project, chip, spec):
    for name,(uh,dcr,sat,rated) in COILS.items():
        if uh!=chip["uh"] or rated<spec["load_ma"]*1.5:
            continue
        rows = [r for r in search(project,name) if r.get("name")==name==r.get("mpn")
                and str(r.get("brand")).startswith("Sunlord(") and str(r.get("package")).startswith("IND-SMD_")]
        if len(rows)!=1:
            continue
        desc = rows[0].get("description") or ""
        if f"电感值:{uh:g}uH;" in desc and f"额定电流:{rated/1000:g}A;" in desc:
            return dict(rows[0],uh=uh,dcr_mohm=dcr,isat_ma=sat,rated_ma=rated,source=COIL_SOURCE)
    raise ValueError("电感完整型号、额定电流或感值无法核实")


def ceramic(project, nf):
    # Approved CL21 X5R order suffixes for the 10 V 0805 series.
    suffix = "MPQNNNE" if nf>10000 else "KPFNNNE"
    pf = str(nf*1000)
    ensure(not pf[2:].strip("0"),"电容数值无法编码")
    part = passive(project,f"CL21A{pf[:2]}{len(pf)-2}{suffix}","C0805","SAMSUNG")
    text = part["description"]
    ensure(f"容值:{nf/1000:g}uF;" in text and "额定电压:10V;" in text
           and "温度系数:X5R;" in text and ("精度:±10%;" in text or "精度:±20%;" in text),
           "电容与所需条件不符")
    return dict(part,nf=nf)


def resistor(project, ohms, *, lower=False):
    ensure(type(ohms) is int and 100000<=ohms<1000000 and ohms%1000==0, "反馈阻值编码超出范围")
    # Keep the adjustable upper arm on one footprint across revisions. The
    # fixed lower arm uses a separate series with a native value readback.
    prefix,package,mw,volts = (("0805W8F","R0805",125,150) if lower else
                               ("0603WAF","R0603",100,75))
    part = passive(project,f"{prefix}{ohms//1000}3T5E",package,"UNI-ROYAL")
    desc = part["description"]
    ensure(f"阻值:{ohms//1000}kΩ;" in desc and "精度:±1%;" in desc and f"功率:{mw}mW;" in desc
           and f"工作电压:{volts}V;" in desc, "反馈电阻参数不符")
    return dict(part,ohms=ohms)


def research(spec,simulator):
    screen(spec)
    project = Project()
    version = project.initialize()
    with project.opened():
        chip,row,data,ranking,excluded = discover(project,spec)
        coil = inductor(project,data,spec)
        calc = tune(spec,data,coil,simulator)
        items = dict(regulator=chip,inductor=coil,cin=ceramic(project,data["cin_nf"]),
                     cout=ceramic(project,calc["cout_nf"]),upper=resistor(project,calc["upper"]),
                     lower=resistor(project,calc["lower"],lower=True))
        codes = list(dict.fromkeys([p["code"] for p in items.values()]+[connectors()[0]["code"]]))
        rows = [row,*project.query(codes[1:])]
    ensure([r.get("code") for r in rows]==codes and all(map(complete,rows)),"实际器件身份、焊盘或符号缺失")
    report = dict(schema="copperpact.library.v1",bridge=version,rows=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    return items,data,calc,ranking,excluded,dict(report,sha256=digest(report))


def build(project_id,spec,proposal,provider,items,data,calc,ranking,excluded,report):
    screen(spec)
    ports = connectors()
    check_connectors([report],ports)
    rows = {r["code"]:r for r in report["rows"]}
    ensure(digest({k:v for k,v in report.items() if k!="sha256"})==report["sha256"],"库报告已变化")
    for key,item in items.items():
        ensure(matched(rows[item["code"]],item),"库详情与选型不符 "+key)
    ensure(items["cout"]["nf"]==calc["cout_nf"] and items["cin"]["nf"]==data["cin_nf"]
           and items["inductor"]["uh"]==data["uh"] and calc["iterations"][-1]["passed"]
           and all(items[k]["ohms"]==calc[k] for k in ("upper","lower")),"实际外围与仿真不一致")
    codes = {k:v["code"] for k,v in items.items()}
    codes.update(source=ports[0]["code"],sink=ports[1]["code"])
    ensure(set(codes.values())==rows.keys() and len(rows)==len(report["rows"]), "器件集合不符")
    bindings = {}
    for code,row in rows.items():
        pins = dict(row["pins"])
        expect = data["pins"] if code==codes["regulator"] else {"1":"1","2":"2"}
        ensure(pins==expect and len(pins)==len(row["pins"]),"引脚与手册或端子定义不符")
        bindings[code] = dict(name=row["name"],device=row["device"],footprint=row["footprint"],
                              roles=[pins[str(i+1)] for i in range(len(pins))])
    library = dict(schema="copperpact.bindings.v1",source=report["sha256"],parts=bindings)
    shapes = symbol_shapes([report],library)
    refs = dict(source="J1",sink="J2",regulator="U1",upper="R1",lower="R2",cin="C1",cout="C2",inductor="L1")
    roles = dict(EN="VIN",VIN="VIN",GND="GND",SW="SW",FB="FB")
    links = dict(spec["connections"],source=ports[0]["ports"],sink=ports[1]["ports"],
                 regulator=[roles[k] for k in bindings[codes["regulator"]]["roles"]])
    nets = {}
    for k,pins in links.items():
        for i,net in enumerate(pins,1):
            nets.setdefault(net,[]).append(f"{k}.{i}")
    # Separate physical pin oracle for the reviewed DBV pinout, independent of model and CAD geometry.
    expect = dict(source=["VIN","GND"],sink=["VOUT","GND"],cin=["VIN","GND"],cout=["VOUT","GND"],
                  upper=["VOUT","FB"],lower=["FB","GND"],inductor=["SW","VOUT"],
                  regulator=["VIN","GND","SW","VIN","FB"])
    ensure(links==expect,"外围或稳压器连接与独立应用图不符")
    study = dict(spec=spec,provider=provider,manual=data,selected=items,excluded=excluded,calculation=calc,
                 proposal_sha256=digest(proposal),library=report["sha256"],comparison=compare(spec),ranking=ranking)
    source = f"TI {data['edition']} · DBV p.{data['pages']['pins']} · Table 4 · {digest(study)}"
    pins = {refs[k]:[codes[k],*v] for k,v in expect.items()}
    oracle = dict(schema="copperpact.expected.v1",project_id=project_id,source=source,pins=pins)
    # Face the switching pin towards the inductor and avoid a long loop around the IC.
    sw = links["regulator"].index("SW")
    side = shapes[codes["regulator"]]["pins"][sw][2]
    ensure(side in ("left","right"),"开关引脚方向尚未核对")
    layout = dict(sections=[["同步降压", [["source","regulator","inductor","sink"],["cin","upper","lower","cout"]]]],
                  rotation=dict(regulator=180 if side=="left" else 0),
                  rails={"GND":"AnalogGround","VIN":"Power","VOUT":"Power"})
    design = dict(schema="copperpact.sheet.v2",name="同步降压",project_id=project_id,source=digest(study),
                  parts={k:[refs[k],v] for k,v in codes.items()},nets=nets,nc=[],layout=layout)
    job = prepare(design,oracle,library,shapes=shapes)
    ensure(not design_check(job),"降压网络与逐脚预期不符")
    return job,study,dict(source=source,pins=pins)
