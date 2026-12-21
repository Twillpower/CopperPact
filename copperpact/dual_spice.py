"""Simulate each IC with its vendor macromodel and propagate measured rail bounds."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from math import ceil, isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .sheet import ensure
from .spice import executable, _number, _run
from .study_progress import update

CAPS = (2200,4700,10000)
RESERVE = 15
E24 = (10,11,12,13,15,16,18,20,22,24,27,30,33,36,39,43,47,51,56,62,68,75,82,91)


def feedback(s,data):
    b,l = data["boost"],data["ldo"]
    ensure(b["vin_mv"][0]<=s["in_mv"]<=s["max_mv"]<=b["vin_mv"][1]
           and l["vin_mv"][0]<=s["in_mv"] and s["max_mv"]<=l["vin_mv"][1]
           and s["aux_ma"]<=l["max_ma"],"工作点超出器件范围")
    ref = b["fb_mv"][1]
    lower = 100000
    ideal = lower*(s["out_mv"]/ref-1)
    upper = min((x*10000 for x in E24),key=lambda x:abs(x-ideal))
    nominal = ref*(1+upper/lower)
    ensure(upper<=b["upper_max"] and lower<=b["lower_max"]
           and abs(nominal-s["out_mv"])*100<=s["out_mv"]*s["tolerance_pct"],"分压档位不满足标称要求")
    ensure(b["l_uh"][0]<=10<=b["l_uh"][1] and b["ff_pf"]==10 and
           max(l["cin_nf"],l["cout_nf"],b["cout_nf"])<=CAPS[0],"缺少已核对的电感或电容档位")
    return dict(upper=upper,lower=lower,ideal_ohm=round(ideal),nominal_mv=round(nominal,2),
                uh=10,cin_nf=b["cin_nf"],ff_pf=b["ff_pf"],local_nf=CAPS[0])


def deck(s,c,stage,vin,model):
    n = _number
    if stage=="boost":
        # Combine the LDO input bypass with C2 only for the cascaded connection.
        cascaded = c["feed"]=="VHI"
        ma = s["load_ma"]+(s["aux_ma"]+0.05 if cascaded else 0)
        total = c["cout_nf"]+(c["local_nf"] if cascaded else 0)
        circuit = f""".subckt stage en fb sw vin gnd
.include vendor.lib
XIC en fb sw vin gnd {model}
.ends stage
Xboost vin fb sw vin 0 stage
Rcoil vin li 0.2
L1 li sw {n(c['uh'])}u
D1 sw out dsch
.model dsch D(Is=2u N=1.07 Rs=0.12 Cjo=50p)
Rtop out fb {n(c['upper'])}
Rbot fb 0 {n(c['lower'])}
Cff out fb {n(c['ff_pf'])}p
Resr out c 0.02
C2 c 0 {n(total)}n
Iload out 0 {n(ma)}m
C1 vin 0 {n(c['cin_nf'])}n
.meas tran peak max i(L1) from=1m to=1.3m"""
    else:
        circuit = f""".subckt linear en gnd vin vout nc
.include vendor.lib
XIC en gnd vin vout nc {model}
.ends linear
Xldo vin 0 vin out nc linear
C3 vin 0 {n(c['local_nf'])}n
C4 out 0 {n(c['local_nf'])}n
Iana out 0 {n(s['aux_ma'])}m"""
    return f"""Vendor transient screening - {stage}
{circuit}
Vin vs 0 pwl(0 0 50u {n(vin)})
Rsrc vs vin 0.1
.options method=gear reltol=0.001 chgtol=1e-13 itl4=150
.temp 25
.tran 100n 1.3m 0 100n uic
.meas tran vearly avg v(out) from=0.8m to=1m
.meas tran vmean avg v(out) from=1m to=1.3m
.meas tran ripple pp v(out) from=1m to=1.3m
.meas tran vmin min v(out) from=1m to=1.3m
.meas tran vmax max v(out) from=1m to=1.3m
.meas tran startmax max v(out)
.meas tran ibus avg i(Vin) from=1m to=1.3m
.end
"""


def measure(log,stage):
    result = {}
    names = "vearly vmean vmin vmax ripple startmax ibus"+(" peak" if stage=="boost" else "")
    for key in names.split():
        hits = re.findall(r"(?im)^\s*"+key+r"\s*=\s*([-+.\de]+)(?=\s|$)",log)
        ensure(len(hits)==1 and isfinite(float(hits[0])),"仿真测量异常 "+key)
        result[key] = float(hits[0])
    ensure(0<result["vmin"]<=result["vmean"]<=result["vmax"]<=result["startmax"]
           and result["ibus"]<0 and result["ripple"]>=0 and
           abs(result["vmax"]-result["vmin"]-result["ripple"])<0.0001 and
           (stage!="boost" or min(result["ripple"],result["peak"])>0),"仿真窗口数据不一致")
    return result


def simulate(path,s,c,data,libs,stage,vin):
    exe = executable(path)
    model = data[stage]["model"]
    lib = libs[stage]
    ensure(sha256(lib).hexdigest()==model["runtime"] and
           re.fullmatch(r"[A-Z0-9]+_TRANS",model["name"]),"模型版本或名称异常")
    netlist = deck(s,c,stage,vin,model["name"])
    with TemporaryDirectory(prefix="copperpact-ti-") as tmp:
        version = re.search(r"\bngspice-([\d.]+)",_run(exe,["-n","--version"],tmp))
        ensure(version,"无法确认仿真器版本")
        (Path(tmp)/"vendor.lib").write_bytes(lib)
        (Path(tmp)/"dual.cir").write_bytes(netlist.encode("ascii"))
        log = _run(exe,["-n","-D","ngbehavior=ps","-b","dual.cir"],tmp,timeout=90)
        result = measure(log,stage)
    return dict(result,stage=stage,vin=vin,version=version[1],deck=netlist,
                sha256=sha256(netlist.encode("ascii")).hexdigest(),model=model["runtime"])


def regulated(s,key,cases):
    v = s[key]/1000
    tol = s["tolerance_pct"]/100
    return all(abs(r["vearly"]-r["vmean"])<v*0.003 and
               v*(1-tol)<=r["vmin"]<=r["vmax"]<=v*(1+tol) for r in cases)


def tune(s,data,libs,path,prior=None):
    c = feedback(s,data)
    inputs = sorted({s["in_mv"]/1000,s["max_mv"]/1000})
    ldo = data["ldo"]
    headroom = (s["aux_mv"]+ldo["drop_mv"])/1000

    def sweep(stage, volts, context=None):
        update("LDO 压差与带载复核" if stage=="ldo" else
               f"升压纹波 · {c['cout_nf']/1000:g} µF"+(" · 移出旁路电容" if context else ""))
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(lambda v:simulate(path,s,context or c,data,libs,stage,v),volts))

    direct = sweep("ldo",inputs)
    works = regulated(s,"aux_mv",direct) and min(inputs)>=headroom
    c.update(direct=direct,feed="VIN" if works else "VHI",iterations=[],
             reason="直供稳压且压差足够" if works else
             ("直供仿真输出越界" if not regulated(s,"aux_mv",direct) else "直供压差不足"))
    ensure(works or s["out_mv"]/1000>headroom,"两条路径都缺少 LDO 压差")
    nf = prior["cout_nf"] if prior else CAPS[0]
    # Extra ripple headroom is a design preference. Never relax the user's
    # ceiling or silently replace parts in an already accepted schematic.
    goal = s["ripple_mv"]*(1-RESERVE/100) if s.get("mixed") and not prior else s["ripple_mv"]
    while True:
        c["cout_nf"] = nf
        runs = sweep("boost",inputs)
        ripple = max(r["ripple"] for r in runs)*1000
        ok = ripple<=s["ripple_mv"] and regulated(s,"out_mv",runs)
        c["iterations"].append(dict(cout_nf=nf,cases=runs,ripple_mv=round(ripple,5),passed=ok))
        ensure(max(r["peak"] for r in runs)*1000<=data["boost"]["ilim_ma"][-1],
               "电感峰值超出已核对的开关电流范围")
        # C3 follows the LDO when its supply is moved. Prefer an A filter
        # that can carry its own load without relying on this extra bypass.
        if ok and not works and not prior and "step_pct" in s and ripple<=goal and nf<CAPS[-1]:
            alone = sweep("boost",inputs,dict(c,feed="VIN"))
            c["iterations"][-1]["standalone"] = alone
            if max(r["ripple"] for r in alone)*1000>goal or not regulated(s,"out_mv",alone):
                nf = next(x for x in CAPS if x>nf)
                continue
        if ok and (ripple<=goal or nf==CAPS[-1]):
            break
        ensure(not prior and nf<CAPS[-1],f"输出或纹波未达标，末轮 {nf} nF、{ripple:.2f} mV，停止出图")
        # First-order C proportional to 1/ripple. Snap up to an available value
        # and require a new transient result even if the estimate looks sufficient.
        local = 0 if works else c["local_nf"]
        target = (nf+local)*ripple/s["ripple_mv"]-local
        nf = next((x for x in CAPS if x>nf and x>=target),CAPS[-1])
    if works:
        c["linear"] = direct
    else:
        lo = min(r["vmin"] for r in runs)
        hi = max(r["vmax"] for r in runs)
        ensure(lo>=headroom and max(r["startmax"] for r in runs)*1000<=ldo["vin_mv"][1],
               "升压轨压差或 LDO 输入上限不满足")
        c["linear"] = sweep("ldo",[lo,hi])
        ensure(regulated(s,"aux_mv",c["linear"]) and
               max(-r["ibus"] for r in c["linear"])*1000<=s["aux_ma"]+0.05,
               "级联 LDO 仿真输出或静态电流超界")
    draw = max(-r["ibus"] for r in runs)
    if works:
        draw += max(-r["ibus"] for r in direct)
    c["input_ua"] = ceil(draw*1e6)
    ensure(c["input_ua"]<=1000*s["available_ma"],"输入平均电流不足")
    return c
