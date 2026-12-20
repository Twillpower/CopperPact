"""Compile one shared-enable test bench for the selected parallel regulators."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from math import isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .sheet import ensure
from .spice import executable, _number, _run


def deck(s, data, vin, step=10):
    n = _number
    modules = s["modules"]
    ext, uv, lamp = (k in modules for k in ("enable","uv","led"))
    # Scope vendor internals separately: two regulators can declare helpers
    # bearing identical names. Only port names are resolved to local nodes.
    lines = ["Parallel regulated outputs", "Rpull vin en 10k", "Ccontrol en 0 10p"]
    for k,m in data.items():
        model = m["model"]
        ensure(k in ("a","b","uv") and re.fullmatch(r"[A-Z0-9]+_TRANS",model["name"]),
               "未知的子电路")
        ports = {"EN":"en","RESET_N":"en","IN":"vin","VIN":"vin","VDD":"vin",
                 "GND":"0","OUT":k,"VOUT":k,"NC":"nc"}
        pins = " ".join(ports[p] for p in model["ports"])
        args = "en vin" if k=="uv" else "en vin "+k
        lines += [f".subckt stage{k} {args}",f".include {k}.lib",
                  "Xdevice "+pins+" "+model["name"],f".ends stage{k}",f"X{k} {args} stage{k}"]
    for k,v,i in (("a","out_mv","load_ma"),("b","aux_mv","aux_ma")):
        lines += [f"C{k}in vin 0 2.2u",f"C{k}out {k} 0 2.2u",f"R{k} {k} 0 {n(s[v]/s[i])}"]
    if ext:
        lines += ["Vgate gate 0 pwl(0 0 215m 0 215.01m 1 220m 1 220.01m 0)",
                  "Ssink en 0 gate 0 sink",".model sink sw(ron=10 roff=1e10 vt=0.5 vh=0.1)"]
    if lamp:
        lines += ["Vsense a probe 0",f"Rled probe lamp {n(s['ohms'])}","Dled lamp 0 red",
                  ".model red D(Is=1e-20 N=2 Rs=8)"]
    dip = ""
    if uv:
        lines.append("Cmonitor vin 0 100n")
        dip = f" 230m {n(vin)} 231m 2.5 240m 2.5 241m {n(vin)}"
    lines += [f"Vin vin 0 pwl(0 0 1m {n(vin)}{dip})",
              ".options method=gear reltol=0.001 itl4=250 trtol=5 abstol=1e-9",
              ".temp 25",f".tran 5u 460m 0 {n(step)}u uic"]
    measures = {"peak":"min i(Vin)","enabled":"when v(en)=0.9 rise=1"}
    windows = {"run":(210,214), "final":(455,460)}
    if ext:
        windows.update(stop=(218,220), restart=(226,229))
    if uv:
        windows.update(hold=(90,110), droop=(237,239), wait=(280,310))
        measures["released"] = "when v(en)=0.9 rise=last"
    if lamp:
        measures["ledamps"] = "avg i(Vsense) from=210m to=214m"
    for label,(start,end) in windows.items():
        for key in ("en","a","b"):
            for op in ("min","max"):
                measures[label+key+op] = f"{op} v({key}) from={start}m to={end}m"
    lines.extend(".meas tran "+k+" "+x for k,x in measures.items())
    return "\n".join(lines+[".end",""]),measures


def validate(s, data, values):
    v = values
    ensure(0 < -v["peak"]*1000 <= s["available_ma"], "输入峰值超过电源能力")
    uv = "uv" in s["modules"]
    if uv:
        ensure(.130<v["enabled"]<.272 and .370<v["released"]<.512, "复位延迟超出手册范围")
    else:
        ensure(0<v["enabled"]<.002, "上拉使能未正常释放")
    for name in ("run","final","restart","stop","hold","droop","wait"):
        if name in ("restart","stop") and "enable" not in s["modules"]:
            continue
        if name in ("hold","droop","wait") and not uv:
            continue
        on = name in ("run","final","restart")
        for k,field in (("a","out_mv"),("b","aux_mv")):
            target = s[field]/1000
            t = s["tolerance_pct"]/100
            lo,hi = v[name+k+"min"],v[name+k+"max"]
            if on:
                ensure(target*(1-t)<=lo<=hi<=target*(1+t) and v[name+"enmin"]>=data[k]["hi"],
                       "带载稳压或使能异常 "+name+"/"+k)
            else:
                ensure(-.05<=lo<=hi<.1 and v[name+"enmax"]<=data[k]["lo"],
                       "关断未通过 "+name+"/"+k)
    if "led" in s["modules"]:
        ensure(0<v["ledamps"]<=.003, "指示支路电流越界")


def run(path,s,data,libs,step=10):
    exe = executable(path)
    def case(vin):
        text,measures = deck(s,data,vin,step)
        with TemporaryDirectory(prefix="copperpact-rails-") as folder:
            for name,raw in libs.items():
                ensure(name in data and sha256(raw).hexdigest()==data[name]["model"]["runtime"],
                       "模型内容已变化")
                (Path(folder)/(name+".lib")).write_bytes(raw)
            (Path(folder)/"test.cir").write_bytes(text.encode("ascii"))
            version = re.search(r"\bngspice-([\d.]+)",_run(exe,["-n","--version"],folder))
            ensure(version, "缺仿真器版本")
            log = _run(exe,["-n","-D","ngbehavior=ps","-b","test.cir"],folder,timeout=90)
        values = {}
        for key in measures:
            hits = re.findall(r"(?im)^\s*"+key+r"\s*=\s*([-+.\de]+)(?=\s|$)",log)
            ensure(len(hits)==1 and isfinite(float(hits[0])), "测量缺失或冲突 "+key)
            values[key] = float(hits[0])
        validate(s,data,values)
        return dict(vin=vin,version=version[1],step_us=step,deck=text,values=values,
                    sha256=sha256(text.encode("ascii")).hexdigest())
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(case,sorted({s["in_mv"]/1000,s["max_mv"]/1000})))
