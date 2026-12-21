"""One source for two vendor subcircuits and an optional averaged buck."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from math import ceil,isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .sheet import ensure
from .spice import executable, _number, _run
from .ti_power import supported
from . import load_step
from .study_progress import update

WINDOW = "from=1.3m to=1.6m"


def averaged(s,proof):
    # SLVSDG1C p.4, DBV typical soft start. Enable at end of the source ramp.
    # Separate from the switched CCM test. The bridge draws duty * inductor
    # current at VIN, so charging the output filter also loads the shared source.
    chip = proof["chip"]
    # Earlier verified runs predate extraction of the DBV time as a field.
    startup = chip.get("startup_us",800)
    ensure(chip["edition"]=="SLVSDG1C" and startup==800,"未核对该降压器的软启动时间")
    ready = 300+startup
    row = proof["runs"][0]
    n = _number
    rh,rl = [n(x/1000) for x in chip["ron_mohm"]]
    ref = n(chip["fb_mv"][1]/1000)
    gain = n(1+row["upper"]/row["lower"])
    return f"""* Averaged synchronous buck, generic PI, conduction losses only
Rci vin ci 0.01
C6 ci 0 {n(chip["cin_nf"])}n
Vref cref 0 pwl(0 0 300u 0 {n(ready)}u {ref})
Rctop vc fbc {n(row["upper"])}
Rcbot fbc 0 {n(row["lower"])}
Gci 0 cint cref fbc 12000
Cci cint 0 1
Rleak cint 0 1G
Bcmd duty 0 v=max(0,min(0.96,{gain}*v(cref)/max(1,v(vin))+v(cint)+0.12*v(cref,fbc)))
Bdraw vin 0 i=v(duty)*i(L2)
Bbridge swc 0 v=v(vin)*v(duty)-i(L2)*({rh}*v(duty)+{rl}*(1-v(duty)))
L2 swc lc {n(chip["uh"])}u
Rdc lc vc {n(proof["dcr_mohm"])}m
Rco vc co 0.01
C7 co 0 {n(proof["cout_nf"])}n
Ithird vc 0 pwl(0 0 {n(ready)}u 0 {n(ready+100)}u {n(s["third_ma"])}m)
.meas tran cpeak max i(L2)
.meas tran busmin min v(vin) from=300u to=1.9m
Brest rest 0 v=i(Vin)+v(duty)*i(L2)
.meas tran restmin min v(rest)
"""


def circuit(s,c,names,vin,step=100):
    n = _number
    ensure(step in (50,100) and c["feed"] in ("VIN","VHI"),"未知联合仿真设置")
    node = "out" if c["feed"]=="VHI" else "vin"
    # Compare two windows after the last load ramp. Preserve dual-rail decks.
    stop,early = ("1.9m","from=1.45m to=1.6m") if "buck" in c else ("1.6m","from=1.1m to=1.3m")
    window = "from=1.6m to=1.9m" if "buck" in c else WINDOW
    pulsed = "step_pct" in s
    if pulsed:
        ensure(s.get("mixed") and "buck" in c,"同步阶跃要求三路电源")
        stop = "2.16m"
    def load(key):
        return load_step.profile(s,key) if pulsed else f"pwl(0 0 800u 0 900u {n(s[key])}m)"
    ensure(names=={"boost":"TPS61040_TRANS","ldo":f"TLV755{s['aux_mv']//100}P_TRANS"}
           and supported(names["ldo"][:-6]), "联合仿真模型与目标规格不符")
    # Separate wrapper scopes isolate macro-internal names. C3 is a real branch
    # here, so it must not be added to C2. Neither output is driven externally.
    netlist = f"""Coupled supply startup and rated load
.subckt stage en fb sw vin gnd
.include boost.lib
XIC en fb sw vin gnd {names['boost']}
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
C2 c 0 {n(c['cout_nf'])}n
.subckt linear en gnd vin vout nc
.include ldo.lib
XIC en gnd vin vout nc {names['ldo']}
.ends linear
Rpath {node} feed 0.05
Xldo feed 0 feed ana nc linear
Ric feed ic 0.02
C3 ic 0 {n(c['local_nf'])}n
Roc ana oc 0.02
C4 oc 0 {n(c['local_nf'])}n
Iload out 0 {load('load_ma')}
Iana ana 0 {load('aux_ma')}
C1 vin 0 {n(c['cin_nf'])}n
Vin vs 0 pwl(0 0 300u {n(vin)})
Rsrc vs vin 0.1
.options method=gear reltol=0.001 chgtol=1e-13 itl4=150 trtol=5 abstol=1e-8 vntol=1e-5
.temp 25
.tran 100n {stop} 0 {n(step)}n uic
.meas tran peak max i(L1) {window}
.meas tran imax min i(Vin)
.meas tran ibus avg i(Vin) {window}
.meas tran feedmin min v(feed) {window}
.meas tran feedmax max v(feed)
"""
    rails = [("a","out","out_mv"),("b","ana","aux_mv")]
    if "buck" in c:
        netlist += load_step.branch(s,c["buck"]) if pulsed else averaged(s,c["buck"])
        rails.append(("c","vc","third_mv"))
    for key,net,field in rails:
        netlist += f""".meas tran {key}early avg v({net}) {early}
.meas tran {key}mean avg v({net}) {window}
.meas tran {key}min min v({net}) {window}
.meas tran {key}max max v({net}) {window}
.meas tran {key}pp pp v({net}) {window}
.meas tran {key}start max v({net})
.meas tran {key}rise when v({net})={n(s[field]*0.0009)} rise=1
"""
        if pulsed:
            netlist += load_step.windows(key,net)
    return netlist+".end\n"


def measurements(log,triple=False,pulsed=False):
    names = ["peak","imax","ibus","feedmin","feedmax"]
    if triple:
        names.extend(["cpeak","busmin","restmin"])
    if pulsed:
        names.extend(load_step.metrics())
    rails = "abc" if triple else "ab"
    names.extend(k+x for k in rails for x in ("early","mean","min","max","pp","start","rise"))
    result = {}
    for key in names:
        hits = re.findall(r"(?im)^\s*"+key+r"\s*=\s*([-+.\de]+)(?=\s|$)",log)
        ensure(len(hits)==1 and isfinite(float(hits[0])),"联合仿真缺少唯一有效测量 "+key)
        result[key] = float(hits[0])
    check_window(result,rails)
    return result


def check_window(result,rails):
    ensure(result["imax"]<=result["ibus"]<0 and result["peak"]>0 and
           0<result["feedmin"]<=result["feedmax"],"联合仿真输入或电感电流异常")
    for k in rails:
        lo,hi = result[k+"min"],result[k+"max"]
        ensure(0<lo<=result[k+"mean"]<=hi<=result[k+"start"] and
               0<result[k+"rise"]<0.0013 and result[k+"pp"]>=0 and
               abs(hi-lo-result[k+"pp"])<0.0001,"联合仿真时窗或峰峰值异常 "+k)
    ensure(result["app"]>0,"升压纹波测量异常")


def simulate(path,s,c,data,libs,vin,step=100,*,original=False):
    exe = executable(path)
    models = {k:data[k]["model"] for k in ("boost","ldo")}
    deck = circuit(s,c,{k:v["name"] for k,v in models.items()},vin,step)
    with TemporaryDirectory(prefix="copperpact-joint-") as tmp:
        version = re.search(r"\bngspice-([\d.]+)",_run(exe,["-n","--version"],tmp))
        ensure(version,"无法核实仿真器版本")
        pulsed = "step_pct" in s
        if pulsed:
            buck = libs["original" if original else "buck"]
            checksum = load_step.LIB if original else load_step.RUNTIME
            ensure(version[1]=="47" and sha256(buck).hexdigest()==checksum,
                   "原厂降压模型或 ngspice 版本不符")
            (Path(tmp)/"buck.lib").write_bytes(buck)
        for key,info in models.items():
            ensure(sha256(libs[key]).hexdigest()==info["runtime"],"联合模型校验失败")
            (Path(tmp)/(key+".lib")).write_bytes(libs[key])
        (Path(tmp)/"joint.cir").write_bytes(deck.encode("ascii"))
        log = _run(exe,["-n","-D","ngbehavior=ps","-b","joint.cir"],tmp,timeout=1800 if pulsed else 135)
        if original:
            hits = re.findall(r"(?im)^\s*cmean\s*=\s*([-+.\de]+)(?=\s|$)",log)
            if len(hits)==1 and abs(float(hits[0])*1000-s["third_mv"])>s["third_mv"]*s["tolerance_pct"]/100:
                raise ValueError(f"原文件满载输出 {float(hits[0]):.5f} V 越界")
        result = measurements(log,"buck" in c,pulsed)
    return dict(result,vin=vin,step_ns=step,version=version[1],deck=deck,
                sha256=sha256(deck.encode("ascii")).hexdigest(),
                models=origins(s,data,original))


def origins(s,data,original=False):
    hashes = {k:data[k]["model"]["runtime"] for k in ("boost","ldo")}
    if "step_pct" in s:
        hashes["buck"] = load_step.LIB if original else load_step.RUNTIME
    return hashes


def check_electrical(s,c,data,runs):
    if "step_pct" in s:
        ensure(s.get("mixed") and c.get("buck",{}).get("vendor")==load_step.MODEL,
               "缺少匹配的降压阶跃模型记录")
    ensure([r["vin"] for r in runs]==sorted({s["in_mv"]/1000,s["max_mv"]/1000}),"输入端点不完整")
    rails = dict(a="out_mv",b="aux_mv")
    if "buck" in c:
        rails["c"] = "third_mv"
    for r in runs:
        if "step_pct" in s:
            load_step.verify(s,r,data["ldo"]["drop_mv"])
        check_window(r,rails)
        if "c" in rails:
            chip = c["buck"]["chip"]
            # With a switching branch, Vsense includes C6. C6 can supply
            # the other branches during a pulse. Bound that residual separately.
            lower = -s["available_ma"]/1000 if "step_pct" in s else r["imax"]
            ensure(chip["vin_mv"][0]<=r["busmin"]*1000<=r["vin"]*1000 and
                   lower<=r["restmin"]<0 and 0<r["cpeak"]*1000<=chip["max_ma"] and
                   -r["ibus"]*r["vin"]*1e6>=sum(s[v]*s[i] for v,i in
                       (("out_mv","load_ma"),("aux_mv","aux_ma"),("third_mv","third_ma")))
                   *(1-s["tolerance_pct"]/100),"三路输入压降、电流或功率不合理")
        for k,field in rails.items():
            v = s[field]/1000
            tol = s["tolerance_pct"]/100
            ensure(v*(1-tol)<=r[k+"min"]<=r[k+"max"]<=v*(1+tol)
                   and abs(r[k+"early"]-r[k+"mean"])<v*0.003,
                   f"{r['vin']:g} V 联合仿真 {k.upper()} 路稳态电压越界或尚未稳定")
            ensure(r[k+"start"]<=v*(1+tol),f"{k.upper()} 路启动过冲，停止出图")
        ensure(r["feedmin"]*1000>=s["aux_mv"]+data["ldo"]["drop_mv"]
               and r["feedmax"]*1000<=data["ldo"]["vin_mv"][1],"联合仿真 LDO 压差或输入越界")
        ensure(r["peak"]*1000<=data["boost"]["ilim_ma"][-1],"联合仿真电感峰值过大")
        ensure(-r["imax"]*1000<=s["available_ma"],
               f"仿真输入峰值 {-r['imax']*1000:.1f} mA，超过可用 {s['available_ma']} mA")
        ensure(r["app"]*1000<=s["ripple_mv"],f"联合仿真纹波 {r['app']*1000:.2f} mV 超限")


def check(s,c,data,runs,*,original=False):
    check_electrical(s,c,data,runs)
    for r in runs:
        ensure(r["sha256"]==sha256(r["deck"].encode("ascii")).hexdigest() and
               r["models"]==origins(s,data,original) and
               r["deck"]==circuit(s,c,{k:data[k]["model"]["name"] for k in ("boost","ldo")},
                                  r["vin"],r["step_ns"]),"联合网表与选型或接线不符")


def compare(path,s,c,data,libs,v):
    # Independently execute the exact same deck with the untouched library.
    # This observation can never stand in for the design's required run.
    record = dict(vin=v,library=load_step.LIB,passed=False)
    try:
        r = simulate(path,s,c,data,libs,v,original=True)
        check(dict(s,in_mv=round(v*1000),max_mv=round(v*1000)),c,data,[r],original=True)
        return dict(record,passed=True,run=r)
    except ValueError as exc:
        return dict(record,error=str(exc)[:200])


def validate(path,s,c,data,libs):
    inputs = sorted({s["in_mv"]/1000,s["max_mv"]/1000})
    runs,comparison = [],[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {pool.submit(simulate,path,s,c,data,libs,v):(False,v) for v in inputs}
        if "step_pct" in s:
            tasks.update({pool.submit(compare,path,s,c,data,libs,v):(True,v) for v in inputs})
        active = set(tasks.values())
        def report():
            labels = [("原版 " if raw else "适配 " if comparison or "step_pct" in s else "")+f"{v:g} V"
                      for raw,v in sorted(active)]
            update("联合仿真 · "+("、".join(labels) or "正在核对测量值"),len(tasks)-len(active),len(tasks))
        report()
        for task in as_completed(tasks):
            raw,v = tasks[task]
            (comparison if raw else runs).append(task.result())
            active.remove((raw,v))
            report()
    runs.sort(key=lambda x:x["vin"])
    check(s,c,data,runs)
    if comparison:
        c["comparison"] = sorted(comparison,key=lambda x:x["vin"])
    c.update(joint=runs,input_ua=max(c["input_ua"],ceil(-min(x["ibus"] for x in runs)*1e6)),
             peak_ua=ceil(-min(x["imax"] for x in runs)*1e6))
