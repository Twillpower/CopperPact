"""Run trusted local ngspice on generated numeric decks. No user-supplied SPICE."""
import hashlib
from math import isfinite
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .sheet import ensure


def _number(value):
    ensure(type(value) in (int,float) and isfinite(value) and 0 < value < 1e9, "仿真参数无效")
    return f"{value:.12g}"


def buck_deck(spec, chip, coil, calc, corner):
    """Synchronous half-bridge with sensed feedback, generic PI and fixed PWM.
    Initial conditions accelerate settling. No source clamps the output.
    """
    vin = spec["in_mv"]/1000
    amps = spec["load_ma"]/1000
    t = 1/chip["hz"]
    inductance = coil["uh"]*1e-6*(chip["min_l"] if corner else 1)
    cap = calc["cout_nf"]*1e-9*(chip["min_c"] if corner else 1)
    ref = chip["fb_mv"][1]/1000
    v = ref*(1+calc["upper"]/calc["lower"])
    rh,rl = [x/1000 for x in chip["ron_mohm"]]
    dcr = coil["dcr_mohm"]/1000
    duty = (v+amps*(rl+dcr))/(vin-amps*(rh-rl))
    ensure(0.05 < duty < 0.93, "占空比超出开关模型范围")
    n = _number
    # Warm start near the ripple trough, then measure after hundreds of cycles.
    i0 = amps - (vin-v)*duty*t/(2*inductance)
    return f"""Synchronous buck screening model, generic controller, steady CCM
Vsource src 0 {n(vin)}
Rfeed src vin 0.02
Rcin vin ci 0.01
Cin ci 0 {n(chip['cin_nf']*1e-9)} ic={n(vin)}
Vref ref 0 {n(ref)}
Rtop out fb {n(calc['upper'])}
Rbottom fb 0 {n(calc['lower'])}
Gintegrator 0 integral ref fb 6000
Cintegrator integral 0 1 ic={n(duty)}
Rleak integral 0 1G
Bcomp command 0 v=min(0.96,max(0.02,v(integral)+0.12*(v(ref)-v(fb))))
Vcarrier ramp 0 pulse(0 1 0 {n(t*0.999)} {n(t*0.0005)} {n(t*0.0005)} {n(t)})
* Smooth complementary PWM, conduction losses only. No simultaneous conduction.
Bpwm pwm 0 v=0.5*(1+tanh(120*v(command,ramp)))
Bdraw vin 0 i=v(pwm)*i(Lfilter)
Bbridge sw 0 v=v(vin)*v(pwm)-i(Lfilter)*({n(rh)}*v(pwm)+{n(rl)}*(1-v(pwm)))
Lfilter sw winding {n(inductance)} ic={n(i0)}
Rdcr winding out {n(dcr)}
Resr out co 0.01
Cout co 0 {n(cap)} ic={n(v)}
Iload out 0 {n(amps)}
.temp 25
.options method=gear reltol=0.0001
.tran {n(t/100)} {n(t*900)} {n(t*720)} {n(t/100)} uic
.meas tran vearly avg v(out) from={n(t*720)} to={n(t*800)}
.meas tran vmean avg v(out) from={n(t*820)} to={n(t*900)}
.meas tran ripple pp v(out) from={n(t*820)} to={n(t*900)}
.meas tran peak max i(Lfilter) from={n(t*820)} to={n(t*900)}
.meas tran valley min i(Lfilter) from={n(t*820)} to={n(t*900)}
.meas tran ibus avg i(Vsource) from={n(t*820)} to={n(t*900)}
.meas tran sense avg v(fb) from={n(t*820)} to={n(t*900)}
.end
"""


def executable(path=None):
    if not path:
        path = shutil.which("ngspice_con") or shutil.which("ngspice")
    ensure(path and Path(path).is_file(), "需要本机 ngspice，请指定 --ngspice 或配置 PATH")
    return str(Path(path).resolve(strict=True))


def _run(exe, args, folder, *, timeout=30):
    try:
        result = subprocess.run([exe,*args],cwd=folder,capture_output=True,timeout=timeout,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("ngspice 启动失败或超时") from exc
    output = (result.stdout+b"\n"+result.stderr).decode("utf8","replace")
    ensure(result.returncode==0 and not re.search(r"(?im)^\s*(fatal|error|warning)|aborted|failed!|timestep too small",output),
           "ngspice 中断、告警或计算未收敛")
    return output


def measurements(log):
    result = {}
    for key in ("vearly","vmean","ripple","peak","valley","ibus","sense"):
        hits = re.findall(r"(?im)^\s*"+key+r"\s*=\s*([-+.\de]+)(?=\s|$)",log)
        ensure(len(hits)==1 and isfinite(float(hits[0])),"缺少唯一仿真测量 " + key)
        result[key] = float(hits[0])
    ensure(result["peak"] > result["valley"] > 0 and result["ibus"] < 0 and
           result["ripple"] > 0 and min(result["vearly"],result["vmean"],result["sense"])>0,
           "仿真超出连续导通范围或测量无效")
    return result


def simulate(path, spec, chip, coil, calc, corner):
    exe = executable(path)
    deck = buck_deck(spec,chip,coil,calc,corner)
    with tempfile.TemporaryDirectory(prefix="copperpact-sim-") as tmp:
        info = _run(exe,["-n","--version"],tmp)
        version = re.search(r"\bngspice-([\d.]+)",info)
        ensure(version,"未能确认 ngspice 版本")
        (Path(tmp)/"power.cir").write_bytes(deck.encode("ascii"))
        values = measurements(_run(exe,["-n","-b","power.cir"],tmp))
    return dict(case="derated" if corner else "nominal",version=version[1],deck=deck,
                sha256=hashlib.sha256(deck.encode("ascii")).hexdigest(),**values)
