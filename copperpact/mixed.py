"""Screen an independent PWM branch before testing shared source loading."""
from copy import deepcopy
from hashlib import sha256
from math import ceil

from . import buck, converter_research as converter, topologies
from .dual_spice import RESERVE
from .logic_manual import read_pdf
from .sheet import ensure
from .spice import buck_deck
from .ti_power import asset


def branch(s,vin):
    ensure(s["in_mv"]<=vin<=s["max_mv"] and 1200<=s["third_mv"]<s["in_mv"]
           and all(type(s[k]) is int for k in ("third_mv","third_ma","third_eff","third_ripple")),
           "C 路必须全程降压且工况完整")
    result = dict(topology="Buck",connections=s["third_links"],ambient_c=s["ambient_c"],
                  tolerance_pct=s["tolerance_pct"],available_ma=s["available_ma"],
                  in_mv=vin,out_mv=s["third_mv"],load_ma=s["third_ma"],
                  efficiency_pct=s["third_eff"],ripple_mv=s["third_ripple"])
    topologies.screen(result)
    return result


def budget(s,c,runs):
    # Bound the steady branch by its calculated and simulated inductor peaks.
    # In the coupled test C already loads VIN. Compare the observed peak
    # with a conservative sum of residual draw and independent PWM peak.
    high = max(max(r["peak_ma"]*1000,ceil(max(x["peak"] for x in r["iterations"][-1]["cases"])*1e6))
               for r in runs)
    low = max(r["input_ua"] for r in runs)
    ab_peak = ceil(-min(r["imax"] for r in c["joint"])*1e6)
    if "dcr_mohm" in c.get("buck",{}):
        mean = max(ceil(-min(r["ibus"] for r in c["joint"])*1e6),low)
        if "step_pct" in s:
            high = max(high,ceil(max(r["cpeak"] for r in c["joint"])*1e6))
        peak = max(ab_peak,ceil(-min(r["restmin"] for r in c["joint"])*1e6)+high)
        ensure(max(mean,peak)<=s["available_ma"]*1000,"三路合计电流预算不足")
        return dict(input_ua=mean,peak_ua=peak)
    ab_mean = ceil(max(-min(r["ibus"] for r in c["joint"]),
                       max(-r["ibus"] for r in c["iterations"][-1]["cases"])
                       + (max(-r["ibus"] for r in c["direct"]) if c["feed"]=="VIN" else 0))*1e6)
    ensure(max(ab_peak+high,ab_mean+low)<=s["available_ma"]*1000,"三路合计电流预算不足")
    return dict(input_ua=ab_mean+low,peak_ua=ab_peak+high)


def research(project,s,c,items,simulator,folder,prior):
    def pages(family):
        ensure(family=="TLV62569","未审核的降压器")
        raw,origin = asset("ds/symlink/tlv62569.pdf",
                           "09b7433e90311c1814d60cae392ea1f18cd93f4a355d7d6c10ca41187af9f93f",folder)
        return read_pdf(raw),origin

    specs = [branch(s,v) for v in sorted({s["in_mv"],s["max_mv"]})]
    part,_,chip,ranking,excluded = converter.discover(project,specs[0],read=pages)
    coil = converter.inductor(project,chip,specs[0])
    fixed = prior["buck"]["cout_nf"] if prior else None
    runs = [buck.tune(spec,chip,coil,simulator,fixed_nf=fixed) for spec in specs]
    # Fit one capacitor for the whole interval, then simulate that exact BOM at both ends.
    nf = max(r["cout_nf"] for r in runs)
    for i,r in enumerate(runs):
        if r["cout_nf"]!=nf:
            runs[i] = buck.tune(specs[i],chip,coil,simulator,fixed_nf=nf)
    c["buck"] = dict(chip=chip,runs=runs,cout_nf=nf,ranking=ranking,excluded=excluded,
                     dcr_mohm=coil["dcr_mohm"])
    items.update(stepdown=part,coil=coil,high=converter.resistor(project,runs[0]["upper"]),
                 low=converter.resistor(project,runs[0]["lower"],lower=True),
                 filterin=converter.ceramic(project,chip["cin_nf"]),filterout=converter.ceramic(project,nf))


def verify(s,c,items,*,legacy=False):
    proof = c["buck"]
    runs,chip,nf = proof["runs"],proof["chip"],proof["cout_nf"]
    ensure(legacy or chip.get("startup_us")==800 and chip["pages"].get("startup")==4,
           "缺少 DBV 软启动依据")
    if not legacy or "dcr_mohm" in proof:
        ensure(("step_pct" in s)==("vendor" in proof),"阶跃试验与降压模型不一致")
        ensure(proof.get("dcr_mohm")==items["coil"]["dcr_mohm"] and
               chip["uh"]==items["coil"]["uh"] and
               all(r["cpeak"]*1000<=min(items["coil"]["isat_ma"],items["coil"]["rated_ma"])
                   for r in c["joint"]),"降压电感与联合仿真不符或电流超限")
    volts = sorted({s["in_mv"],s["max_mv"]})
    ensure(len(runs)==len(volts) and items["filterout"]["nf"]==nf and
           items["filterin"]["nf"]==chip["cin_nf"] and items["stepdown"]["mpn"] in chip["orders"],
           "降压器、滤波参数或端点缺失")
    for vin,r in zip(volts,runs):
        spec = branch(s,vin)
        def replay(_,point,data,coil,calc,corner):
            row = deepcopy(r["iterations"][-1]["cases"][int(corner)])
            netlist = buck_deck(point,data,coil,calc,corner)
            ensure(row["deck"]==netlist and row["sha256"]==sha256(netlist.encode("ascii")).hexdigest()
                   and row["case"]==("derated" if corner else "nominal") and row["ripple"]>0,
                   "降压仿真记录与端点或外围不符")
            return row
        expected = buck.tune(spec,chip,items["coil"],None,replay,fixed_nf=nf)
        ensure(all(r[k]==v for k,v in expected.items() if k!="iterations")
               and r["iterations"][-1]==expected["iterations"][-1]
               and items["high"]["ohms"]==r["upper"] and items["low"]["ohms"]==r["lower"],
               "C 路分压、额定值或瞬态记录不符")
    ensure(all(c[k]==v for k,v in budget(s,c,runs).items()),"合计预算与仿真不一致")


def connect(s,links,bindings,codes):
    # The model's node names are local to C. Never merge feedback or switch nets.
    nodes = dict(SW="SWC",FB="FBC",VOUT="VC",VIN="VIN",GND="GND")
    for part,leg in zip(("coil","high","low","filterin","filterout"),topologies.LEGS):
        links[part] = [nodes[node] for node in s["third_links"][leg]]
    pins = dict(nodes,EN="VIN")
    links["stepdown"] = [pins[role] for role in bindings[codes["stepdown"]]["roles"]]
    links["third"] = ["VC","GND"]


def layout(plan,shapes,codes):
    side = shapes[codes["stepdown"]]["pins"][2][2]
    ensure(side in ("left","right"),"降压开关引脚方向未知")
    plan["rotation"]["stepdown"] = 180 if side=="left" else 0
    plan["rails"]["VC"] = "Power"
    plan["sections"].append(["同步降压", [["stepdown","coil","third"],["filterin","high","low","filterout"]]])


def summary(c,items,limit,pct=None):
    from .load_step import summary as steps
    proof = c["buck"]
    runs = proof["runs"]
    worst = max(r["iterations"][-1]["ripple_mv"] for r in runs)
    efficiency = min(row["efficiency_pct"] for r in runs for row in r["iterations"][-1]["cases"])
    joint = c["joint"]
    ripple = max(max(x["app"] for x in joint)*1000,c["iterations"][-1]["ripple_mv"])
    margin = 100*(1-ripple/limit)
    return (f"\nA 纹波余量 {margin:.1f}%（设计目标 {RESERVE}%"
            + ("，余量偏小，请复核" if margin<RESERVE else "") + "）。"
            f"三路共源最低 {min(r['busmin'] for r in joint):.3f} V，"
            f"C {'原厂适配模型' if pct else '平均模型'}最低稳态 {min(r['cmin'] for r in joint):.3f} V。"
            f"\nC 路 {items['stepdown']['mpn']} · TI {proof['chip']['edition']} 表 4。"
            f"R3/R4 {runs[0]['upper']}/{runs[0]['lower']} Ω，L2 {items['coil']['uh']} µH，"
            f"C7 {proof['cout_nf']/1000:g} µF。简化 PWM 两端点及降额最差纹波 {worst:.2f} mV，"
            f"导通损耗估算最低效率 {efficiency:.1f}%。峰值预算 {c['peak_ua']/1000:g} mA。"
            + (steps(joint,pct) if pct else "C 路仅做典型软启和简化控制，不代表实际开关尖峰。"))
