"""Reviewed TLV62569 PSpice adapter and common-source load transients."""
from hashlib import sha256
from io import BytesIO
from math import isfinite
import re
from zipfile import ZipFile

from .sheet import ensure
from .spice import _number
from .ti_power import asset

ARCHIVE = "af0d920f2659195de7ba1437b4b435a33f01e128abf99a4c8a39abbcf515bd5d"
LIB = "ff1fcd570d0bdd234c5ac1494c827fac9aeb24714e4da440fea329efaba6448e"
RUNTIME = "9cbc6225d39362ed0ba85be302cac91fa2f007e2ea43c1c3fa5b9b325adef0b0"
MODEL = dict(url="https://www.ti.com/lit/mo/slvmbw3a/slvmbw3a.zip",sha256=ARCHIVE,library=LIB,
             runtime=RUNTIME,name="TLV62569_TRANS",ports="EN FB SW VIN GND",
             adapter="ngspice-47 / X_U10_U19 internal logic RINT 1 -> 1.000001 ohm")
WINDOWS = dict(pre=(1250,1320),up=(1320,1600),down=(1900,2160),post=(2090,2160))
LOAD_ON_US = 1100


def vendor(folder,*,original=False):
    raw,origin = asset("mo/slvmbw3a/slvmbw3a.zip",ARCHIVE,folder)
    ensure(origin["url"]==MODEL["url"] and sha256(raw).hexdigest()==ARCHIVE,"降压模型包不符")
    with ZipFile(BytesIO(raw)) as z:
        entry = z.getinfo("TLV62569_PSPICE_TRANS/TLV62569_TRANS.lib")
        ensure(entry.file_size==116934,"降压模型大小异常")
        lib = z.read(entry)
    ensure(sha256(lib).hexdigest()==LIB and
           lib.splitlines().count(b".SUBCKT TLV62569_TRANS EN FB SW VIN GND")==1,
           "降压模型版本或端口不符")
    if original:
        return lib
    # Two equal-strength logic outputs can leave LDRV at exactly VTHRESH
    # indefinitely in ngspice. Split only the feedback inverter, retaining
    # every power device and control path. Do not write to the original ZIP.
    text = lib.decode("cp1252")
    gate, = re.findall(r"(?is)\.SUBCKT INV_BASIC_GEN .*?\.ENDS INV_BASIC_GEN",text)
    adapted,count = re.subn(r"(X_U10_U19 +U10_LS_ON_Z LDRV )INV_BASIC_GEN",r"\1INV_TIE_GEN",text)
    gate = gate.replace("INV_BASIC_GEN","INV_TIE_GEN").replace("RINT YINT Y 1","RINT YINT Y 1.000001")
    result = (adapted+"\r\n"+gate+"\r\n").encode("cp1252")
    ensure(count==1 and sha256(result).hexdigest()==RUNTIME,"降压模型适配校验失败")
    return result


def profile(s,key):
    pct = s["step_pct"]
    ensure(type(pct) is int and 10<=pct<=90,"三路同步阶跃的起始负载需在 10%～90%")
    rated = s[key]
    low = _number(rated*pct/100)+"m"
    return (f"pwl(0 0 {LOAD_ON_US}u 0 1200u {low} 1320u {low} 1340u {_number(rated)}m "
            f"1900u {_number(rated)}m 1920u {low})")


def branch(s,b):
    n = _number
    row,chip = b["runs"][0],b["chip"]
    ensure(b.get("vendor")==MODEL and chip["edition"]=="SLVSDG1C" and chip["startup_us"]==800,
           "降压阶跃试验缺少匹配的 DBV 原厂模型")
    return f"""* TLV62569 TRANS with reviewed logic tie adapter
.subckt stepdown en fb sw vin gnd
.include buck.lib
XIC en fb sw vin gnd TLV62569_TRANS
.ends stepdown
Vsense vin inputc 0
Xbuck inputc fbc swc inputc 0 stepdown
Rci inputc ci 0.01
C6 ci 0 {n(chip['cin_nf'])}n
Rctop vc fbc {n(row['upper'])}
Rcbot fbc 0 {n(row['lower'])}
L2 swc lc {n(chip['uh'])}u
Rdc lc vc {n(b['dcr_mohm'])}m
Rco vc co 0.01
C7 co 0 {n(b['cout_nf'])}n
Ithird vc 0 {profile(s,'third_ma')}
Brest rest 0 v=i(Vin)+i(Vsense)
.save v(out) v(ana) v(vc) v(feed) v(vin) v(rest) i(Vin) i(L1) i(L2) i(Vsense)
.meas tran restmin min v(rest)
.meas tran busmin min v(vin) from=300u to=2160u
.meas tran cpeak max i(L2)
.meas tran cbus avg i(Vsense) from=1600u to=1900u
.meas tran cavg avg i(L2) from=1600u to=1900u
.meas tran sourcepre avg i(Vin) from=1250u to=1320u
.meas tran sourcepost avg i(Vin) from=2090u to=2160u
.meas tran feedstep min v(feed) from=1250u to=2160u
"""


def windows(key,net):
    return "".join(f".meas tran {key}{name}{op} {op} v({net}) from={a}u to={b}u\n"
                   for name,(a,b) in WINDOWS.items() for op in ("min","avg","max"))


def metrics():
    return ["cbus","cavg","sourcepre","sourcepost","feedstep"]+[
        k+w+op for k in "abc" for w in WINDOWS for op in ("min","avg","max")]


def verify(s,r,drop_mv):
    keys = metrics()+["ibus","cpp","vin","astart","bstart","cstart"]
    ensure(r.get("version")=="47" and all(type(r.get(k)) in (int,float) and isfinite(r[k]) for k in keys),
           "三路阶跃测量或仿真器版本不符")
    ensure(0<r["cbus"] and abs(1000*r["cavg"]-s["third_ma"])<=0.02*s["third_ma"] and
           r["ibus"]<min(r["sourcepre"],r["sourcepost"]) and
           max(r["sourcepre"],r["sourcepost"])<0,"阶跃电流未跟随负载")
    ensure(r["feedstep"]*1000>=s["aux_mv"]+drop_mv,"阶跃期间 LDO 输入余量不足")
    ensure(0<r["cpp"]*1000<=s["third_ripple"],"原厂模型满载降压纹波越界")
    for k,target in zip("abc",("out_mv","aux_mv","third_mv")):
        v = s[target]/1000
        tol = v*s["tolerance_pct"]/100
        for w in WINDOWS:
            low,mean,high = [r[k+w+op] for op in ("min","avg","max")]
            ensure(v-tol<=low<=mean<=high<=v+tol and high<=r[k+"start"]+1e-5,
                   f"{r['vin']:g} V {k.upper()} 路阶跃 {w} {low:.4f}～{high:.4f} V 越界")
        # The recovery interval is a subset of the unloading window.
        ensure(r[k+"downmin"]<=r[k+"postmin"] and r[k+"postmax"]<=r[k+"downmax"],
               f"{k.upper()} 路恢复窗口与卸载区间不一致")
        ensure(abs(r[k+"postavg"]-r[k+"preavg"])<=v*0.01,
               f"{k.upper()} 路卸载后未恢复至初始均值的额定电压 1% 范围内")


def summary(runs,pct):
    result = []
    for k in "abc":
        low = min(r[k+w+"min"] for w in ("up","down") for r in runs)
        high = max(r[k+w+"max"] for w in ("up","down") for r in runs)
        result.append(f"{k.upper()} {low:.4f}～{high:.4f} V")
    return (f"\nTI 三模型同步加载 {pct}% → 满载 → {pct}%，每沿 20 µs。"
            +"，".join(result)+f"。C 满载最差纹波 {1000*max(r['cpp'] for r in runs):.2f} mV。"
            "卸载后 170～240 µs 复核恢复。降压采用 SLVMBW3A，已适配内部逻辑门电阻，需实物复核。")
