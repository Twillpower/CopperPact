"""Two vendor subcircuits, one physical supply. Require both outputs in the same run."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from math import ceil,isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .sheet import ensure
from .spice import executable, _number, _run
from .ti_power import MODELS

WINDOW = "from=1.3m to=1.6m"


def circuit(s,c,names,vin,step=100):
    n = _number
    ensure(step in (50,100) and c["feed"] in ("VIN","VHI"),"未知联合仿真设置")
    node = "out" if c["feed"]=="VHI" else "vin"
    ensure(names=={"boost":"TPS61040_TRANS","ldo":f"TLV755{s['aux_mv']//100}P_TRANS"}
           and names["ldo"][:-6] in MODELS, "联合仿真模型与目标规格不符")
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
Iload out 0 pwl(0 0 800u 0 900u {n(s['load_ma'])}m)
Iana ana 0 pwl(0 0 800u 0 900u {n(s['aux_ma'])}m)
C1 vin 0 {n(c['cin_nf'])}n
Vin vs 0 pwl(0 0 300u {n(vin)})
Rsrc vs vin 0.1
.options method=gear reltol=0.001 chgtol=1e-13 itl4=150 trtol=5 abstol=1e-8 vntol=1e-5
.temp 25
.tran 100n 1.6m 0 {n(step)}n uic
.meas tran peak max i(L1) {WINDOW}
.meas tran imax min i(Vin)
.meas tran ibus avg i(Vin) {WINDOW}
.meas tran feedmin min v(feed) {WINDOW}
.meas tran feedmax max v(feed)
"""
    for key,net in (("a","out"),("b","ana")):
        netlist += f""".meas tran {key}early avg v({net}) from=1.1m to=1.3m
.meas tran {key}mean avg v({net}) {WINDOW}
.meas tran {key}min min v({net}) {WINDOW}
.meas tran {key}max max v({net}) {WINDOW}
.meas tran {key}pp pp v({net}) {WINDOW}
.meas tran {key}start max v({net})
.meas tran {key}rise when v({net})={n(s['out_mv' if key=='a' else 'aux_mv']*0.0009)} rise=1
"""
    return netlist+".end\n"


def measurements(log):
    names = ["peak","imax","ibus","feedmin","feedmax"]
    names.extend(k+x for k in "ab" for x in ("early","mean","min","max","pp","start","rise"))
    result = {}
    for key in names:
        hits = re.findall(r"(?im)^\s*"+key+r"\s*=\s*([-+.\de]+)(?=\s|$)",log)
        ensure(len(hits)==1 and isfinite(float(hits[0])),"联合仿真缺少唯一有效测量 "+key)
        result[key] = float(hits[0])
    ensure(result["imax"]<=result["ibus"]<0 and result["peak"]>0 and
           0<result["feedmin"]<=result["feedmax"],"联合仿真输入或电感电流异常")
    for k in "ab":
        lo,hi = result[k+"min"],result[k+"max"]
        ensure(0<lo<=result[k+"mean"]<=hi<=result[k+"start"] and
               0<result[k+"rise"]<0.0013 and result[k+"pp"]>=0 and
               abs(hi-lo-result[k+"pp"])<0.0001,"联合仿真时窗或峰峰值异常 "+k)
    ensure(result["app"]>0,"升压纹波测量异常")
    return result


def simulate(path,s,c,data,libs,vin,step=100):
    exe = executable(path)
    models = {k:data[k]["model"] for k in ("boost","ldo")}
    deck = circuit(s,c,{k:v["name"] for k,v in models.items()},vin,step)
    with TemporaryDirectory(prefix="copperpact-joint-") as tmp:
        version = re.search(r"\bngspice-([\d.]+)",_run(exe,["-n","--version"],tmp))
        ensure(version,"无法核实仿真器版本")
        for key,info in models.items():
            ensure(sha256(libs[key]).hexdigest()==info["runtime"],"联合模型校验失败")
            (Path(tmp)/(key+".lib")).write_bytes(libs[key])
        (Path(tmp)/"joint.cir").write_bytes(deck.encode("ascii"))
        log = _run(exe,["-n","-D","ngbehavior=ps","-b","joint.cir"],tmp,timeout=90)
        result = measurements(log)
    return dict(result,vin=vin,step_ns=step,version=version[1],deck=deck,
                sha256=sha256(deck.encode("ascii")).hexdigest(),
                models={k:v["runtime"] for k,v in models.items()})


def check(s,c,data,runs):
    ensure([r["vin"] for r in runs]==sorted({s["in_mv"]/1000,s["max_mv"]/1000}),"输入端点不完整")
    for r in runs:
        for k,field in (("a","out_mv"),("b","aux_mv")):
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
        ensure(r["sha256"]==sha256(r["deck"].encode("ascii")).hexdigest() and
               r["models"]=={k:data[k]["model"]["runtime"] for k in ("boost","ldo")} and
               r["deck"]==circuit(s,c,{k:data[k]["model"]["name"] for k in ("boost","ldo")},
                                  r["vin"],r["step_ns"]),"联合网表与选型或接线不符")


def validate(path,s,c,data,libs):
    inputs = sorted({s["in_mv"]/1000,s["max_mv"]/1000})
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda v:simulate(path,s,c,data,libs,v),inputs))
    check(s,c,data,runs)
    c.update(joint=runs,input_ua=max(c["input_ua"],ceil(-min(x["ibus"] for x in runs)*1e6)),
             peak_ua=ceil(-min(x["imax"] for x in runs)*1e6))
