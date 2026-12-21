"""Build a boost rail and route the LDO input from the accepted simulation."""
from datetime import datetime, timezone
import re

from .contract import digest
from .converter_research import ceramic, resistor
from .datasheets import check_connectors
from .dual_dialog import screen
from .dual_spice import feedback, tune
from . import joint, mixed
from .library import Project, complete, search, symbol_shapes
from .power_research import connectors, matched, passive
from .sheet import prepare, design_check, ensure
from .ti_power import consult
from .study_progress import update


def ports(spec=None):
    rails = ["VIN","VHI","VLO"]
    if spec and spec.get("mixed"):
        rails.append("VC")
    return [dict(code=connectors()[0]["code"],ports=[net,"GND"]) for net in rails]


def discover(project,s,folder):
    data,libs,items,ranking = {},{},{},[]
    for stage,key,part in (("boost","regulator","TPS61040"),("ldo","ldo",f"TLV755{s['aux_mv']//100}P")):
        rows = [r for r in search(project,part) if r.get("mpn")==r.get("name") and
                str(r.get("brand")).startswith("TI(") and re.fullmatch(r"C[1-9]\d{0,10}",r.get("code") or "")
                and str(r.get("package")).startswith("SOT-23-5") and (r.get("mpn") or "").startswith(part)]
        ensure(rows,"系统库没有可核实的候选 "+part)
        manual,libs[stage] = consult(part,s["aux_mv"],folder)
        data[stage] = manual
        checks = (["功能类型:升压型;","输出类型:可调;"] if stage=="boost" else
                  ["输出类型:固定;",f"输出电压:{s['aux_mv']/1000:g}V;",f"输出电流:{manual['max_ma']}mA;"])
        valid = []
        for r in rows:
            ok = r["mpn"]==manual["order"] and all(t in (r.get("description") or "") for t in checks)
            ranking.append(dict(mpn=r["mpn"],code=r["code"],eligible=ok))
            if ok:
                valid.append(r)
        ensure(len(valid)==1,"无法唯一匹配手册在产订货号和库规格 "+part)
        items[key] = valid[0]
    return items,data,libs,ranking


def passives(project,c,rectified=None):
    coil = passive(project,"SWPA4018S100MT","IND-SMD_L4.0-W4.0","Sunlord")
    diode = rectified or passive(project,"B5819W","SOD-123F_L2.7-W1.6-LS3.8-RD-1","GOODWORK")
    ff = passive(project,"CL10C100JB8NNNC","C0603","SAMSUNG")
    for row,conditions in [
        (coil,[f"电感值:{c['uh']}uH;","额定电流:840mA;","饱和电流(Isat):1.6A;"]),
        (diode,["整流电流:1A;"] if rectified else
               ["正向压降(Vf):580mV@1A;","直流反向耐压(Vr):40V;","整流电流:1A;"]),
        (ff,[f"容值:{c['ff_pf']}pF;","额定电压:50V;","温度系数:C0G;"])]:
        ensure(all(token in row["description"] for token in conditions),"无源件参数不符 "+row["mpn"])
    caps = {nf:ceramic(project,nf) for nf in sorted({c["cin_nf"],c["cout_nf"],c["local_nf"]})}
    return dict(inductor=dict(coil,uh=c["uh"]),diode=diode,ff=dict(ff,pf=c["ff_pf"]),
                upper=resistor(project,c["upper"]),lower=resistor(project,c["lower"],lower=True),
                cin=caps[c["cin_nf"]],cout=caps[c["cout_nf"]],
                ldoin=caps[c["local_nf"]],ldoout=caps[c["local_nf"]])


def research(spec,simulator,folder,prior=None):
    screen(spec)
    update("查询立创库 · 核对 TI 手册、订货号与模型")
    project = Project()
    version = project.initialize()
    with project.opened():
        items,data,libs,ranking = discover(project,spec,folder)
        diode = None
        if spec.get("rectifier"):
            from .rectifier import choose
            update("查询 ST 整流器 · 核对手册、极性与压降、漏电条件")
            row,doc,candidates = choose(project,spec,data["boost"],folder)
            diode = dict(row,evidence=doc,candidates=candidates)
        calc = tune(spec,data,libs,simulator,prior)
        if spec.get("mixed"):
            update("降压支路 · 校验手册、选型与降额仿真")
            mixed.research(project,spec,calc,items,simulator,folder,prior)
            if "step_pct" in spec:
                from . import load_step
                libs["original"] = load_step.vendor(folder,original=True)
                libs["buck"] = load_step.vendor(folder)
                calc["buck"]["vendor"] = dict(load_step.MODEL)
        joint.validate(simulator,spec,calc,data,libs)
        if spec.get("mixed"):
            calc.update(mixed.budget(spec,calc,calc["buck"]["runs"]))
        update("联合仿真核验通过 · 正在匹配外围物料与封装")
        items.update(passives(project,calc,diode))
        codes = list(dict.fromkeys([p["code"] for p in items.values()]+[ports()[0]["code"]]))
        rows = project.query(codes)
    ensure([r.get("code") for r in rows]==codes and all(map(complete,rows)),"实际器件身份、焊盘或符号缺失")
    report = dict(schema="copperpact.library.v1",bridge=version,rows=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    return items,data,calc,ranking,dict(report,sha256=digest(report))


def verify(spec,data,c,items,*,legacy=False):
    screen(spec)
    if spec.get("rectifier"):
        from .rectifier import check
        check(items["diode"],items["diode"]["evidence"],spec,data["boost"])
    if not legacy or "joint" in c or spec.get("mixed"):
        ensure(c.get("joint"),"缺少双路联合仿真")
        context = c
        if legacy and spec.get("mixed") and "dcr_mohm" not in c["buck"]:
            context = {k:v for k,v in c.items() if k!="buck"}
        joint.check(spec,context,data,c["joint"])
    if spec.get("mixed"):
        mixed.verify(spec,c,items,legacy=legacy)
    ensure(all(c[k]==v for k,v in feedback(spec,data).items()) and c["iterations"][-1]["passed"]
           and c["iterations"][-1]["cout_nf"]==c["cout_nf"]==items["cout"]["nf"]
           and c["iterations"][-1]["ripple_mv"]<=spec["ripple_mv"]
           and c["feed"] in ("VIN","VHI") and c["cin_nf"]==items["cin"]["nf"]
           and items["ldoin"]["nf"]==items["ldoout"]["nf"]==c["local_nf"]
           and items["inductor"]["uh"]==c["uh"] and items["ff"]["pf"]==c["ff_pf"]
           and all(items[k]["ohms"]==c[k] for k in ("upper","lower")),"所选外围与仿真不一致")


def build(project_id,spec,proposal,provider,items,data,calc,ranking,report):
    verify(spec,data,calc,items)
    check_connectors([report],ports(spec))
    ensure(digest({k:v for k,v in report.items() if k!="sha256"})==report["sha256"],"库报告已变化")
    rows = {r["code"]:r for r in report["rows"]}
    for key,item in items.items():
        ensure(item["code"] in rows and matched(rows[item["code"]],item),"库详情与选型不符 "+key)
    codes = {k:v["code"] for k,v in items.items()}
    codes.update(source=ports()[0]["code"],sink=ports()[1]["code"],aux=ports()[2]["code"])
    triple = spec.get("mixed")
    if triple:
        codes["third"] = ports(spec)[3]["code"]
    ensure(set(codes.values())==rows.keys() and len(rows)==len(report["rows"]),"器件集合不符")
    special = {codes["regulator"]:data["boost"]["pins"],codes["ldo"]:data["ldo"]["pins"],
               codes["diode"]:{"1":"K","2":"A"}}
    bindings = {}
    if spec.get("rectifier"):
        special[codes["diode"]] = items["diode"]["evidence"]["pins"]
    if triple:
        special[codes["stepdown"]] = calc["buck"]["chip"]["pins"]
    for code,row in rows.items():
        pins = dict(row["pins"])
        ensure(pins==special.get(code,{"1":"1","2":"2"}) and len(pins)==len(row["pins"]),
               "引脚与手册或端子定义不符 "+code)
        bindings[code] = dict(name=row["name"],device=row["device"],footprint=row["footprint"],
                              roles=[pins[str(i+1)] for i in range(len(pins))])
    library = dict(schema="copperpact.bindings.v1",source=report["sha256"],parts=bindings)
    shapes = symbol_shapes([report],library)
    refs = dict(source="J1",sink="J2",aux="J3",regulator="U1",ldo="U2",inductor="L1",diode="D1",
                upper="R1",lower="R2",cin="C1",cout="C2",ldoin="C3",ldoout="C4",ff="C5")
    feed = calc["feed"]
    functions = dict(regulator=dict(SW="SW",GND="GND",EN="VIN",VIN="VIN",FB="FB"),
                     ldo=dict(IN=feed,EN=feed,GND="GND",OUT="VLO",NC=None),diode=dict(A="SW",K="VHI",C="VHI"))
    links = {k:[mapping[role] for role in bindings[codes[k]]["roles"]] for k,mapping in functions.items()}
    for k,rail in (("source","VIN"),("sink","VHI"),("aux","VLO"),("cin","VIN"),("cout","VHI"),
                   ("ldoin",feed),("ldoout","VLO"),("lower","FB")):
        links[k] = [rail,"GND"]
    links.update(inductor=["VIN","SW"],upper=["VHI","FB"],ff=["VHI","FB"])
    if triple:
        refs.update(stepdown="U3",coil="L2",high="R3",low="R4",filterin="C6",filterout="C7",third="J4")
        mixed.connect(spec,links,bindings,codes)
    nets,nc = {},[]
    for k,pins in links.items():
        for i,net in enumerate(pins,1):
            (nc if net is None else nets.setdefault(net,[])).append(f"{k}.{i}")
    # DBV package-number check independent of library role order.
    expect = dict(source=["VIN","GND"],sink=["VHI","GND"],aux=["VLO","GND"],
                  regulator=["SW","GND","FB","VIN","VIN"],ldo=[feed,"GND",feed,None,"VLO"],
                  diode=["VHI","SW"],inductor=["VIN","SW"],upper=["VHI","FB"],lower=["FB","GND"],
                  cin=["VIN","GND"],cout=["VHI","GND"],ff=["VHI","FB"],ldoin=[feed,"GND"],ldoout=["VLO","GND"])
    if triple:
        expect.update(stepdown=["VIN","GND","SWC","VIN","FBC"],coil=["SWC","VC"],
                      high=["VC","FBC"],low=["FBC","GND"],filterin=["VIN","GND"],
                      filterout=["VC","GND"],third=["VC","GND"])
    ensure(links==expect,"电源支路的物理引脚与应用电路不符")
    study = dict(spec=spec,provider=provider,manual=data,selected=items,calculation=calc,
                 proposal_sha256=digest(proposal),library=report["sha256"],ranking=ranking)
    source = f"TI {data['boost']['edition']} / {data['ldo']['edition']} · DBV · {digest(study)}"
    pins = {refs[k]:[codes[k],*v] for k,v in expect.items()}
    oracle = dict(schema="copperpact.expected.v1",project_id=project_id,source=source,pins=pins)
    layout = dict(sections=[["升压", [["source","inductor","regulator","diode","sink"],
                                     ["cin","upper","lower","ff","cout"]]],
                            ["线性稳压",[["ldoin","ldo","ldoout","aux"]]]],
                  rotation=dict(regulator=180,diode=180),
                  rails={"GND":"AnalogGround","VIN":"Power","VHI":"Power","VLO":"Power"})
    if triple:
        mixed.layout(layout,shapes,codes)
    design = dict(schema="copperpact.sheet.v2",name="三路电源" if triple else "双路电源",project_id=project_id,source=digest(study),
                  parts={k:[refs[k],v] for k,v in codes.items()},nets=nets,nc=nc,layout=layout)
    job = prepare(design,oracle,library,shapes=shapes)
    if spec.get("supply_tree"):
        job["page"]["supply_tree"] = [["ldo",0],["ldo",2],["ldoin",0]]
    ensure(not design_check(job),"电源网络与逐脚预期不符")
    return job,study,dict(source=source,pins=pins)


def summary(study):
    c,items = study["calculation"],study["selected"]
    coupled = "dcr_mohm" in c.get("buck",{})
    rails = "三路" if coupled else "A/B"
    trace = " → ".join(f"{x['cout_nf']/1000:g} µF / {x['ripple_mv']:.2f} mV" for x in c["iterations"])
    model = study["manual"]["ldo"]["model"]
    extra = (f"从 TI 索引发现 {model['part']}，原始模型分压 {model['divider_mv']} mV。\n"
             if "index" in model else "")
    if study["spec"].get("rectifier"):
        doc = items["diode"]["evidence"]
        extra += (f"ST {doc['part']} · 25 ℃ 时 1 A 压降上限 {doc['vf_mv']} mV，"
                  f"20 V 漏电上限 {doc['leak_ua']} µA。仿真使用通用肖特基近似。\n")
    if c.get("comparison"):
        extra += "Buck 原文件对照 " + "、".join(
            f"{r['vin']:g} V "+("通过" if r["passed"] else "未通过") for r in c["comparison"])+"。以下为适配版。\n"
    return (extra+f"{items['regulator']['mpn']} + {items['ldo']['mpn']}。"
            f"低端直供 B {c['direct'][0]['vmean']:.3f} V，{c['reason']}，选 {c['feed']} 供电。"
            f"\nTI 分级仿真，C2 / 最差纹波 {trace}。"
            f"R1/R2 {c['upper']}/{c['lower']} Ω，L1 {c['uh']} µH。"
            f"\n联合启动及带载复核，A 最差纹波 {max(x['app'] for x in c['joint'])*1000:.2f} mV，"
            f"B {c['joint'][0]['bmean']:.3f} V，{rails}输入峰值 {max(-r['imax'] for r in c['joint'])*1000:.2f} mA。"
            "仅覆盖指定上升时间，降额、热和实板仍需复核。"
            + (mixed.summary(c,items,study["spec"]["ripple_mv"],study["spec"].get("step_pct")) if coupled else ""))
