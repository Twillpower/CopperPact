"""Build local PSpice text circuits and compare exported voltages with a verified study."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from hashlib import sha256
import json
from math import fsum, isfinite
from pathlib import Path
import re
import tempfile

from . import joint, load_step, ti_power
from .chat_revision import baseline
from .contract import digest
from .dual_dialog import screen
from .sheet import ensure

DEFINITION = re.compile(rb"(?im)^[ \t]*\.(?:subckt|model)\s+([a-z0-9_]+)\b")
FILES = ("boost.lib","ldo.lib","buck.lib")
OPEN_NC = "Icp_nc nc 0 DC 0"
PRINT = ".PRINT TRAN V([out]) V([ana]) V([vc])"
SIGNATURE = re.compile(r"\bCPCASE_[A-F0-9]{24}\b",re.I)


def qualify(libs):
    """Scope collisions in known input libraries. PSpice forbids nested definitions."""
    ensure(len(libs)==3 and sha256(libs[2]).hexdigest()==load_step.LIB,"降压库必须为原文件")
    reserved = set()
    result,changes = {},{}
    for name,raw,prefix in zip(reversed(FILES),reversed(libs),(b"",b"CPL_",b"CPA_")):
        names = set(DEFINITION.findall(raw.upper()))
        duplicates = sorted(names & reserved)
        changes[name] = [key.decode() for key in duplicates]
        if duplicates:
            ensure(prefix not in raw.upper(),"模型隔离前缀冲突")
            pattern = rb"(?i)(?<![a-z0-9_])(?:" + b"|".join(duplicates) + rb")(?![a-z0-9_])"
            original = raw
            raw = re.sub(pattern,lambda m:prefix+m[0],raw)
            ensure(raw.replace(prefix,b"")==original,"模型标识变换不可逆")
        renamed = set(DEFINITION.findall(raw.upper()))
        ensure(renamed and not renamed.intersection(reserved) and len(renamed)==len(names),
               "模型内部名称仍有冲突")
        reserved.update(renamed)
        result[name] = raw
    return result,changes


def native(deck,case):
    """Flatten only the three known wrappers. All power circuit elements are kept."""
    ensure(SIGNATURE.fullmatch(case),"对照工况标识不合法")
    result = [case]+['.INC "'+name+'"' for name in FILES]
    wrappers = {}
    lines = iter(deck.splitlines()[1:])
    for line in lines:
        if line.startswith(".subckt "):
            key = line.split()[1]
            include = next(lines,"")
            chip = next(lines,"").split()
            ensure(include.startswith(".include ") and include.split()[1] in FILES and
                   chip[0]=="XIC" and chip[1:-1]==line.split()[2:] and
                   next(lines,"")==".ends "+key,"三路子电路端口不一致")
            wrappers[key] = chip[-1]
        elif line.startswith("X"):
            pins,key = line.rsplit(" ",1)
            result.append(pins+" "+wrappers.pop(key))
            if key=="linear":
                # PSpice checks even the unconnected terminal. An ideal
                # zero-current branch leaves the device electrically open.
                ensure(pins.split()[-1]=="nc","线性稳压器 NC 端口不符")
                result.append(OPEN_NC)
        elif line.startswith((".save ",".meas ","Brest ","* ",".options ",".tran ",".end")):
            continue
        else:
            ensure(line.startswith(("R","L","C","I","V","D",".temp ",".model ")),"未知原生仿真语句")
            result.append(line)
    ensure(not wrappers and sum(line.startswith("X") for line in result)==3,"未识别三路电源")
    result.extend([".OPTIONS NUMDGT=8 LIMPTS=0 RELTOL=.001 CHGTOL=1E-13 ITL4=150 ABSTOL=1E-8 VNTOL=1E-5",
                   ".TRAN 100n 2.16m 0 100n SKIPBP",PRINT,".END",""])
    return "\r\n".join(result).encode("ascii")


def prepare(folder,assets,*,st_model=False):
    job,_,report,study,_ = baseline(folder)
    ensure("filter_revision" not in study and "parallel" not in job["parts"],
           "并联改版需使用与重开副本绑定的复算记录，禁止套用原单颗网表")
    s,c = study["spec"],study["calculation"]
    ensure(s.get("mixed") and "step_pct" in s,"需要经过重开核验的三路阶跃工程")
    screen(s)
    data,models = {},[]
    for key,part in (("boost","TPS61040"),("ldo",f"TLV755{s['aux_mv']//100}P")):
        manual,lib = ti_power.consult(part,s["aux_mv"],assets)
        ensure(digest(manual)==digest(study["manual"][key]),"厂商手册或模型与设计不符")
        data[key] = manual
        models.append(lib)
    models.append(load_step.vendor(assets,original=True))
    files,renamed = qualify(models)
    joint.check(s,c,data,c["joint"])
    manifest = dict(schema="copperpact.pspice.v1",project=report["project_sha256"],job=digest(job),
                    renamed=renamed,library={k:sha256(v).hexdigest() for k,v in files.items()},
                    original={k:v["model"]["original"] for k,v in data.items()}|{"buck":load_step.LIB},
                    cases=[],release_allowed=False)
    if st_model:
        from . import rectifier
        item = study["selected"]["diode"]
        ensure(s.get("rectifier") and job["parts"]["diode"]["code"]==item["code"]
               and job["parts"]["diode"]["pins"]==["VHI","SW"],"工程缺少已核实的 ST 整流器")
        rectifier.check(item,item["evidence"],s,data["boost"])
        card,manifest["rectifier"] = rectifier.model(item["mpn"],assets)
    for r in c["joint"]:
        # Rebuild from numeric values and requalified names. No caller-provided circuit text is executed.
        deck = joint.circuit(s,c,{k:v["model"]["name"] for k,v in data.items()},r["vin"],r["step_ns"])
        ensure(r["step_ns"]==100 and deck==r["deck"],"设计仿真网表与记录不一致")
        identity = [manifest["project"],manifest["library"],r["sha256"],PRINT,OPEN_NC]
        if st_model:
            identity.append(manifest["rectifier"])
        stamp = "CPCASE_"+digest(identity)[:24].upper()
        circuit = native(deck,stamp)
        if st_model:
            old = b"D1 sw out dsch\r\n.model dsch D(Is=2u N=1.07 Rs=0.12 Cjo=50p)\r\n"
            ensure(circuit.count(old)==1,"未找到唯一整流器近似模型")
            circuit = circuit.replace(old,b"D1 sw out "+item["mpn"].encode("ascii")+b"\r\n"+card)
        stem = "vin"+str(round(r["vin"]*1000))
        files[stem+".cir"] = circuit
        manifest["cases"].append(dict(stem=stem,vin=r["vin"],stamp=stamp,source=r["sha256"],
                                      circuit=sha256(circuit).hexdigest()))
    files["manifest.json"] = json.dumps(manifest,sort_keys=True,indent=2).encode()
    return files,manifest,study


def adapted_deck(circuit,reference,*,startup=False,charge=False):
    """Use solver controls from the rebuilt ngspice deck with the exported components."""
    network,marker,_ = circuit.decode("ascii").replace("\r\n","\n").partition(".OPTIONS ")
    controls = [line for line in reference.splitlines()
                if line.startswith(("Brest ",".options ",".save ",".meas ",".tran "))]
    ensure(marker and sum(line.startswith(".tran ") for line in controls)==1,"缺少求解器控制项")
    if startup:
        start = load_step.LOAD_ON_US
        ensure(network.count(f"pwl(0 0 {start}u 0 ")==3,"无法确定同步加载前的时间区间")
        controls.append(f".meas tran inrush min i(Vin) from=0 to={start}u")
    deck = (network+"\n".join(controls)+"\n.end\n").encode("ascii")
    if b"\nEdb" in deck:
        from .nonideal import linearize
        return linearize(deck,charge=charge)
    ensure(not charge,"缺少电荷模型")
    return deck


def charge_deck(circuit,reference):
    """One further run with Q(V)/V, limited to the unloaded starting interval."""
    deck = adapted_deck(circuit,reference,startup=True,charge=True)
    stop = f"{load_step.LOAD_ON_US/1000:g}m".encode()
    short,count = re.subn(rb"(?m)^\.tran 100n \S+ 0 100n uic$",
                          b".tran 100n "+stop+b" 0 100n uic",deck)
    lines = [s for s in short.splitlines() if not s.startswith(b".meas ")
             or s.startswith((b".meas tran arise ",b".meas tran inrush "))]
    ensure(count==1 and sum(s.startswith(b".meas ") for s in lines)==2,"电荷等效启动工况不符")
    return b"\n".join(lines)+b"\n"


def charge_metrics(log,deck):
    def value(key):
        found = re.findall(r"(?im)^\s*"+key+r"\s*=\s*([-+.\de]+)(?=\s|$)",log)
        ensure(len(found)==1,"电荷等效启动测量不完整")
        return float(found[0])
    us,amps = value("arise")*1e6,-value("inrush")
    ensure(0<us<=load_step.LOAD_ON_US and 0<amps<float("inf"),"电荷等效启动测量无效")
    return dict(charge_us=us,charge_a=amps,charge_sha256=sha256(deck).hexdigest())


def adapted(path,assets,files,manifest,study,*,startup=False):
    """Independent ngspice rerun. Never read a circuit or a library from the comparison directory."""
    from .spice import executable, _run
    exe = executable(path)
    buck = load_step.vendor(assets)
    with tempfile.TemporaryDirectory() as here:
        ensure(re.search(r"\bngspice-47\b",_run(exe,["-n","--version"],here)),"需要 ngspice 47")
    def measure(pair):
        case,r = pair
        circuit = files[case["stem"]+".cir"]
        deck = adapted_deck(circuit,r["deck"],startup=startup)
        with tempfile.TemporaryDirectory(prefix="copperpact-flat-") as tmp:
            for name in FILES:
                (Path(tmp)/name).write_bytes(buck if name=="buck.lib" else files[name])
            (Path(tmp)/"flat.cir").write_bytes(deck)
            log = _run(exe,["-n","-D","ngbehavior=ps","-b","flat.cir"],tmp,timeout=1800)
            metrics = joint.measurements(log,True,True)
            if "corner" in case:
                sensitivity = charge_deck(circuit,r["deck"])
                (Path(tmp)/"charge.cir").write_bytes(sensitivity)
                second = _run(exe,["-n","-D","ngbehavior=ps","-b","charge.cir"],tmp,timeout=1800)
                metrics.update(charge_metrics(second,sensitivity))
        if startup:
            hit = re.findall(r"(?im)^\s*inrush\s*=\s*([-+.\de]+)(?=\s|$)",log)
            ensure(len(hit)==1 and metrics["imax"]<=float(hit[0])<0,"缺少有效启动浪涌测量")
            metrics["inrush_a"] = -float(hit[0])
        load_step.verify(study["spec"],dict(metrics,vin=r["vin"],version="47"),study["manual"]["ldo"]["drop_mv"])
        return dict(metrics,vin=r["vin"],version="47",deck_sha256=sha256(deck).hexdigest())
    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(measure,zip(manifest["cases"],study["calculation"]["joint"],strict=True)))


def wave(text,case):
    # Vendor library comments can contain words like "Error EOUT redefined".
    # Only skip actual comment lines. An ORPSIM failure can return exit code 0.
    errors = re.search(r"(?im)^(?![ \t]*\*)[^\r\n]*?\b(?:error|aborted|convergence problem|simulation interrupted)\b[^\r\n]*",text)
    if errors:
        raise ValueError("原生仿真失败 "+errors[0].strip()[:180])
    ensure(set(SIGNATURE.findall(text.upper()))=={case} and
           re.search(r"(?i)\bPSpice\b",text) and
           len(re.findall(r"(?im)^[ \t]*JOB CONCLUDED[ \t]*\r?$",text))==1,
           "原生输出版本、工况标识或运行状态不符")
    rows = []
    reading = False
    for line in text.splitlines():
        cells = line.upper().split()
        if cells==["TIME","V(OUT)","V(ANA)","V(VC)"]:
            reading = True
        elif reading and cells:
            if len(cells)==4 and all(re.fullmatch(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:E[-+]?\d+)?",v) for v in cells):
                # The last time can print as 2.1599999E-03. Compare in decimal
                # so an exact 100 ps rounding difference survives conversion.
                t = Decimal(cells[0])
                voltages = list(map(float,cells[1:]))
                ensure(0<=t<=1 and abs(t-Decimal(len(rows)).scaleb(-7))<=Decimal("1e-10")
                       and all(isfinite(v) for v in voltages),
                       "原生波形缺样、重号、步长或电压异常")
                rows.append(voltages)
            elif not set(line.strip())<={"-"," "}:
                reading = False
    ensure(len(rows)==21601,"需要三路 0～2.16 ms 完整的 100 ns 打印表")
    return rows


def compare(study,r,rows):
    s = study["spec"]
    checks = []
    for index,(rail,target) in enumerate(zip("abc",("out_mv","aux_mv","third_mv"))):
        nominal = s[target]/1000
        tol = nominal*s["tolerance_pct"]/100
        for window,(a,b) in dict(load_step.WINDOWS,full=(1600,1900)).items():
            values = [row[index] for row in rows[10*a:10*b+1]]
            avg = fsum(values[1:-1]+[values[0]/2,values[-1]/2])/(len(values)-1)
            lo,hi = min(values),max(values)
            full = window=="full"
            key = rail+("" if full else window)
            ref = r[key+("mean" if full else "avg")]
            limit = {"a":s["ripple_mv"],"c":s["third_ripple"]}.get(rail) if full else None
            pp = (hi-lo)*1000
            checks.append(dict(rail=rail,window=window,min_v=lo,max_v=hi,mean_v=avg,pp_mv=pp,
                               delta_mean_mv=(avg-ref)*1000,
                               delta_pp_mv=pp-r[rail+"pp"]*1000 if full else None,
                               voltage_ok=nominal-tol<=lo<=hi<=nominal+tol and
                               (limit is None or pp<=limit)))
    return dict(vin=r["vin"],windows=checks,voltage_ok=all(x["voltage_ok"] for x in checks))


def read_wave(path,stamp):
    ensure(path.is_file() and path.resolve()==path and path.stat().st_size<=32000000,
           "缺少完整的本机 PSpice 输出 "+path.name)
    raw = path.read_bytes()
    return wave(raw.decode("latin1"),stamp),sha256(raw).hexdigest()


def inspect(folder,files,manifest,study,*,reference=None):
    for name,content in files.items():
        path = folder/name
        ensure(path.resolve()==path and path.stat().st_size==len(content) and path.read_bytes()==content,
               "原生复算文件已变化 "+name)
    reports = []
    runs = study["calculation"]["joint"] if reference is None else reference
    for case,r in zip(manifest["cases"],runs,strict=True):
        ensure(case["vin"]==r["vin"],"参照输入端点不符")
        path = folder/(case["stem"]+".out")
        rows,checksum = read_wave(path,case["stamp"])
        reports.append(dict(compare(study,r,rows),sha256=checksum))
    return dict(endpoints=reports,voltage_ok=all(x["voltage_ok"] for x in reports),
                equivalent=None,release_allowed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing",type=Path)
    parser.add_argument("--ti-assets",type=Path)
    parser.add_argument("--st-model",action="store_true",help="另用核实过的 ST 器件模型复算，保留原设计记录")
    parser.add_argument("--ngspice",type=Path,help="以本机 ngspice 47 和适配降压模型复算同一展开电路")
    parser.add_argument("--compare",type=Path,help="已导出的本机目录，含对应 PSpice .out 文件")
    args = parser.parse_args()
    try:
        files,manifest,study = prepare(args.drawing,args.ti_assets,st_model=args.st_model)
        reference = None
        if args.ngspice:
            reference = adapted(args.ngspice,args.ti_assets,files,manifest,study)
        if args.compare is None:
            root = Path(tempfile.mkdtemp(prefix="pspice-",dir="runs"))
            for name,content in files.items():
                with (root/name).open("xb") as f:
                    f.write(content)
            if reference is not None:
                with (root/"ngspice.json").open("x",encoding="utf8") as f:
                    json.dump(dict(solver="ngspice-47",buck=load_step.RUNTIME,release_allowed=False,
                                   endpoints=reference),f,indent=2,allow_nan=False)
            print("已生成本机网表，尚未运行 PSpice。请勿转发厂商模型。",root)
            return
        report = inspect(args.compare.resolve(),files,manifest,study,reference=reference)
        if reference is not None:
            report.update(reference="同一展开电路，ngspice 47 与适配降压模型",buck=load_step.RUNTIME,
                          rectifier=manifest.get("rectifier"))
        elif args.st_model:
            report.update(rectifier=manifest["rectifier"],reference="原设计的通用整流器与适配降压模型，存在多项变量")
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError) as exc:
        parser.exit(1,str(exc)+"\n")
    print(json.dumps(report,indent=2,allow_nan=False))
    if not report["voltage_ok"]:
        parser.exit(2,"原生采样电压未通过指定窗口筛查。\n")


if __name__=="__main__":
    main()
