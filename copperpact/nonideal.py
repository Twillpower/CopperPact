"""Apply a host-specified supply envelope to regenerated three-rail decks."""
from hashlib import sha256
import json
from math import isfinite
import re

from . import filter_balance, mlcc
from .contract import digest
from .sheet import ensure


ROLES = {"1":("cin","vin","vin"),"3":("ldoin","ic","vin"),"4":("ldoout","oc","aux_mv"),
         "6":("filterin","ci","vin"),"7":("filterout","co","third_mv")}
PARAMS = ("limit_ma","input_mohm","input_nh","branch_mohm","branch_nh","pad_pf")
MODEL = "mlcc-q-local-v3"


def settings(spec,corners):
    ensure(spec["ambient_c"]==25 and spec["in_mv"]<spec["max_mv"],"需要 25 °C 和不同的输入端点")
    ensure(type(corners) is list and len(corners)==2,"需要低端、高端两组电源及布线边界")
    for entry in corners:
        ensure(type(entry) is dict and set(entry)==set(PARAMS),"电源及布线字段不完整")
        for k,upper in zip(PARAMS,(spec["available_ma"],500,200,200,100,100)):
            x = entry[k]
            ensure(type(x) in (int,float) and isfinite(x) and 0.01<=x<=upper,"限流或寄生估值越界 "+k)


def apply_case(data,case,config,spec,parts):
    # JSON and argparse may represent the same measured integer as 10 or 10.0.
    # Keep both the deck identity and the printed evidence stable on replay.
    config = {k:int(v) if v==int(v) else v for k,v in config.items()}
    title,sep,body = data.decode("ascii").partition("\r\n")
    ensure(sep and title==case["stamp"] and sha256(data).hexdigest()==case["circuit"],
           "输入工况原始网表变化")
    def change(pattern,replacement):
        nonlocal body
        body,n = re.subn(r"(?m)^"+pattern+r"(?=\r$)",lambda _:replacement,body)
        ensure(n==1,"没有匹配唯一的电源或电容支路 "+pattern)
    # Forward current ceiling and original source slope. The loop R and L are
    # additional round-trip PCB values, not an extracted board or a foldback curve.
    rs, = re.findall(r"(?m)^Rsrc vs vin ([\d.]+)\r$",body)
    ensure(0<float(rs)<=1,"源内阻不符")
    change(r"Rsrc vs vin [\d.]+",
           f"Glimit vs pad VALUE={{MIN({config['limit_ma']/1000:.10g},V(vs,pad)/{rs})}}\r\n"
           f"Rtrace pad bus {config['input_mohm']:.10g}m\r\n"
           f"Ltrace bus vin {config['input_nh']:.10g}n")
    # A local bypass at the rectifier, a second capacitor at the far end of
    # the trace. Keep the regulator sense/load on the local DC output.
    coil, = re.findall(r"(?m)^Rcoil vin li [\d.]+(?=\r$)",body)
    change(r"Rcoil vin li [\d.]+",f"Cpad sw 0 {config['pad_pf']:.10g}p\r\n"+coil)
    for token,(role,node,rail) in ROLES.items():
        target = case["vin"] if rail=="vin" else spec[rail]/1000
        info = parts[role]
        dc = [tuple(p) for p in info["dc"]]
        value = info["nf"]*(1+mlcc.interp(dc,target)/100)
        before = f"C{token} {node} 0 {info['nf']}n"
        part = ""
        if role=="cin":
            part = f"Rcinpcb {node} capin {info['esr_ohm']:.10g}\r\n"
            node = "capin"
        change(before,part+f"C{token} {node} 0 {value:.10g}n")
    for role,tag,node,code in [("cout","2","c","Resr"),("parallel","2par","cpar","Resr2")]:
        info = parts[role]
        line = f"{code} out {node} {info['esr_ohm']:.10g}"
        if role=="cout":
            line = (f"{code} out es{tag} {info['esr_ohm']:.10g}\r\n"
                    f"Rloop{tag} es{tag} tr{tag} {config['branch_mohm']:.10g}m\r\n"
                    f"Lloop{tag} tr{tag} {node} {config['branch_nh']:.10g}n")
        change(f"{code} out {node} "+r"[\d.]+",line)
        change(f"C{tag} {node} 0 {info['nf']}n",mlcc.branch(tag,node,info,spec["out_mv"]/1000))
    stamp = "CPCASE_"+digest([title,config,body])[:24].upper()
    data = (stamp+sep+body).encode("ascii")
    return data,dict(case,stamp=stamp,circuit=sha256(data).hexdigest(),corner=config)


def decks(inputs,parts,corners):
    spec = inputs[2]["spec"]
    settings(spec,corners)
    values = [parts[k]["nf"] for k in ("cout","parallel")]
    files,meta = filter_balance.decks(inputs,values)
    meta["model"] = dict(kind=MODEL,estimated=True,
                         sources={r:[p["mpn"],p["sha256"]] for r,p in parts.items()})
    for i,(case,entry) in enumerate(zip(meta["cases"],corners,strict=True)):
        key = case["stem"]+".cir"
        files[key],meta["cases"][i] = apply_case(files[key],case,entry,spec,parts)
    files["manifest.json"] = json.dumps(meta,sort_keys=True,indent=2).encode()
    return files,meta


def linearize(deck,*,charge=False):
    """Independent ngspice approximation from the exact printed Q(V) knots."""
    text = deck.decode("ascii")
    if "Edb" not in text:
        return deck
    def capacitance(m):
        pairs = [tuple(map(float,p)) for p in re.findall(r"\(([-+.\de]+),([-+.\de]+)\)",m[4])]
        ensure(len(pairs)==13 and pairs[0]==(0,0) and
               all(a[0]<b[0] and sum(a)<sum(b) for a,b in zip(pairs,pairs[1:])),
               "输出支路电荷表异常")
        q,v = pairs[9]
        # Slope across the two knots bracketing the setpoint, or Q(V)/V for
        # the charging sensitivity study. Neither is a nonlinear transient.
        gain = (q/(v+q) if charge else
                (pairs[10][0]-pairs[8][0])/(sum(pairs[10])-sum(pairs[8])))
        return f"C{m[1]} {m[2]} 0 {float(m[5][:-1])*gain:.10g}n"
    pattern = (r"(?m)^Edb(\w+) (\w+) (\w+) TABLE \{V\(\3\)\} = "
               r"(\([^\n]+\)(?:\n\+ \([^\n]+\))*)\nC\1 \3 0 (\d+n)")
    text,n = re.subn(pattern,capacitance,text)
    ensure(n==2 and "Edb" not in text,"无法唯一转换两支路的电荷模型")
    return text.encode("ascii")
