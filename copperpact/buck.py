"""Checked TLV625 family application data and bounded SPICE-driven filter selection."""
from math import ceil, floor
import re

from .regulator import E24, E96
from .sheet import ensure
from .spice import simulate


def manual(pages, family):
    # Table 4 uses horizontal position to encode meaning. Parsed text alone
    # cannot prove the column positions. Only use the reviewed revision.
    text = ["\n".join(" ".join(line.split()) for line in page.replace("μ","µ").splitlines()
                      if line.strip()) for page in pages]
    full = "\n".join(text)
    ensure(family=="TLV62569" and family in text[0] and "Texas Instruments" in text[0]
           and set(re.findall(r"\bSLVSDG\w+\b",full))=={"SLVSDG1C"}, "未审核的开关芯片手册或版本")
    sources = {}
    def one(name,pattern):
        found = [(i,m.groups()) for i,page in enumerate(text,1) for m in re.finditer(pattern,page,re.M)]
        ensure(len(found)==1,"手册缺失或重复 " + name)
        sources[name],groups = found[0]
        return groups
    roles, = one("pins",r"NAME SOT23-5 SOT23-6 SOT563-6\n([\s\S]{1,1400}?)\nNC -")
    pairs = re.findall(r"^(EN|GND|SW|VIN|FB) ([1-5]) \d \d (?:I|PWR)\b",roles,re.M)
    pins = {num:key for key,num in pairs}
    ensure(len(pairs)==5 and set(pins)==set("12345") and len(set(pins.values()))==5,
           "五脚封装定义不完整")
    low,high = one("supply",r"^VIN Input voltage ([\d.]+) ([\d.]+) V$")
    imax, = one("load",r"^IOUT Output current 0 ([\d.]+) A$")
    # The neighbouring DDC and DRL packages have a different startup time.
    startup, = one("startup",r"^TLV62569DBV (\d+)\ntSS Soft startup time [^\n]+ µs$")
    ensure(startup=="800" and sources["startup"]==4,"DBV 软启动时间与审核版本不符")
    fb = one("feedback",r"^VFB Feedback regulation voltage ([\d.]+) ([\d.]+) ([\d.]+) V$")
    ron = one("bridge",r"High-side FET on resistance (\d+)\nRDS\(on\) mΩ\nLow-side FET on resistance (\d+)")
    freq, = one("clock",r"^fSW Switching frequency VOUT = [\d.]+ V ([\d.]+) MHz$")
    cin, = one("input_filter",r"^C1 ([\d.]+) µF, Ceramic Capacitor, 10 V, X7R")
    inductance, = one("coil",r"^L1 ([\d.]+) µH, Power Inductor,")
    rmax, = one("divider",r"^(\d+) kΩ for R2\. Larger currents")
    one("filters",r"Table 4\. Matrix of Output Capacitor and Inductor Combinations\nCOUT \[µF\]\(2\)\n"
        r"VOUT \[V\] L \[µH\]\(1\)\n4\.7 10 22 2 x 22 100\n0\.6 ≤VOUT < 1\.2 1 \+\n2\.2 \+\+\(3\)\n"
        r"1\.2 ≤VOUT < 1\.8 1 \+ \+\n2\.2 \+\+\(3\) \+\n1\.8 ≤VOUT 1 \+ \+ \+\n2\.2 \+\+\(3\) \+ \+")
    dl, = one("inductor_derating",r"effective inductance can vary by \+20% and -(\d+)%")
    dc, = one("capacitor_derating",r"effective capacitance can vary by \+20% and -(\d+)%")
    orders = {m[1]:i for i,page in enumerate(text,1) for m in re.finditer(
        r"^(TLV62569DBV[RT]) Active Production SOT-23 \(DBV\) \| 5 ",page,re.M)}
    ensure(orders and float(inductance)==2.2 and "X7R or X5R" in full and dl=="30" and dc=="50",
           "手册订货项、LC 或介质不符")
    def milli(v):
        return round(float(v)*1000)
    return dict(edition="SLVSDG1C",pages=sources,pins=pins,orders=orders,startup_us=int(startup),
                vin_mv=[milli(low),milli(high)],max_ma=milli(imax),fb_mv=list(map(milli,fb)),
                ron_mohm=list(map(int,ron)),hz=round(float(freq)*1e6),cin_nf=milli(cin),
                uh=float(inductance),lower_max=int(rmax)*1000,min_l=1-int(dl)/100,min_c=1-int(dc)/100)


def calculate(spec, chip, coil):
    vin,out,load = spec["in_mv"],spec["out_mv"],spec["load_ma"]
    ensure(chip["vin_mv"][0]<=vin<=chip["vin_mv"][1] and 1200<=out<vin and
           0<load<=chip["max_ma"],"超出已核对的输入、输出或负载范围")
    lo,typ,hi = chip["fb_mv"]
    ensure(0<lo<typ<hi<out and coil["uh"]==chip["uh"],"反馈基准或电感不符")
    # Keep divider current near 6 microamps and below the manufacturer's R2 limit.
    bottom = max(x*1000 for x in range(10,201,10) if x*1000<=min(chip["lower_max"],typ*1000/6))
    ideal = bottom*(out/typ-1)
    values = {x*1000 for x in E96}|{x*10000 for x in E24}
    ensure(min(values)<=ideal<=max(values),"上臂超出已审核的物料编码范围")
    top = min(values,key=lambda x:(abs(ideal-x),x))
    vmin = floor(lo*(1+top*.99/(bottom*1.01)))
    vmax = ceil(hi*(1+top*1.01/(bottom*.99)))
    tol = spec["tolerance_pct"]
    ensure(vmin*100>=out*(100-tol) and vmax*100<=out*(100+tol) and vmax<vin,
           "反馈基准与 1% 电阻偏差下的输出超出要求")
    delta = out*(1-out/vin)*1e6/(chip["hz"]*coil["uh"]*chip["min_l"])
    peak = ceil(load+delta/2)
    ensure(load>delta/2 and peak*1.3<=coil["isat_ma"] and peak<=coil["rated_ma"]
           and peak<=chip["max_ma"],"连续导通或电感峰值余量不足")
    return dict(upper=top,lower=bottom,nominal_mv=round(typ*(1+top/bottom),2),range_mv=[vmin,vmax],
                duty=round(out/vin,5),peak_ma=peak,delta_ma=ceil(delta),
                input_ua=ceil(vmax*load*100000/(vin*spec["efficiency_pct"])))


def tune(spec, chip, coil, simulator, evaluate=simulate, *, fixed_nf=None):
    calc = calculate(spec,chip,coil)
    ensure(calc["input_ua"]<=spec["available_ma"]*1000,"最大输出角点下输入电流预算不足")
    # Table 4, 2.2 uH row. Only single-capacitor combinations are supported.
    candidates = [10000,22000] if calc["nominal_mv"]>=1800 else [22000]
    if fixed_nf is not None:
        ensure(fixed_nf in candidates,"指定输出电容不在已审核范围")
        candidates = [fixed_nf]
    history = []
    for nf in candidates:
        calc["cout_nf"] = nf
        cases = [evaluate(simulator,spec,chip,coil,calc,flag) for flag in (False,True)]
        for row in cases:
            ma = 1000*row["peak"]
            v = row["vmean"]*1000
            ensure(abs(row["vearly"]-row["vmean"])<.001 and abs(row["sense"]*1000-chip["fb_mv"][1])<2
                   and calc["range_mv"][0]<=v<=calc["range_mv"][1],"仿真稳态或反馈偏离手算")
            ensure(row["valley"]>0 and ma<=min(coil["rated_ma"],chip["max_ma"],coil["isat_ma"]/1.3)
                   and 0 < -row["ibus"]*1000<=spec["available_ma"],"仿真导通或峰值电流超出界限")
            row["efficiency_pct"] = round(v*spec["load_ma"]/(-row["ibus"]*spec["in_mv"]*10),3)
            ensure(spec["efficiency_pct"]<=row["efficiency_pct"]<100,"简化导通损耗模型下效率目标不可达")
        ripple = max(x["ripple"] for x in cases)*1000
        ok = ripple<=spec["ripple_mv"]
        history.append(dict(cout_nf=nf,cases=cases,ripple_mv=round(ripple,5),passed=ok))
        if ok:
            return dict(calc,iterations=history)
    raise ValueError("已用尽表列单电容组合，峰峰纹波仍超限，停止出图。"+
                     " / ".join(f"{r['cout_nf']/1000:g} µF {r['ripple_mv']} mV" for r in history))
