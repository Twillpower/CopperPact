"""Re-evaluate a verified boost output filter without writing to the schematic."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import subprocess
import tempfile

from . import joint, load_step, pspice
from .contract import digest
from .dual_spice import CAPS, RESERVE
from .sheet import ensure
from .study_progress import update
from .workspace import fingerprint


def variant(files,manifest,old,nf):
    """Copy only a regenerated, verified deck. Each candidate has distinct case IDs."""
    ensure(nf in CAPS and old in CAPS and old<=nf,"输出电容不在已核对的档位内")
    if nf==old:
        return files,manifest
    changed = dict(files)
    meta = dict(manifest,cases=[],trial=dict(before_nf=old,after_nf=nf))
    for case in manifest["cases"]:
        key = case["stem"]+".cir"
        circuit = files[key]
        before = f"C2 c 0 {old}n\r\n".encode("ascii")
        after = f"C2 c 0 {nf}n\r\n".encode("ascii")
        stamp = "CPCASE_"+digest([case["stamp"],nf,case["circuit"]])[:24].upper()
        title,sep,body = circuit.partition(b"\r\n")
        ensure(title==case["stamp"].encode("ascii") and body.count(b"\r\n"+before)==1
               and sha256(circuit).hexdigest()==case["circuit"],"升压滤波支路或工况已变化")
        changed[key] = stamp.encode("ascii")+sep+body.replace(b"\r\n"+before,b"\r\n"+after)
        meta["cases"].append(dict(case,stamp=stamp,circuit=sha256(changed[key]).hexdigest()))
    changed["manifest.json"] = json.dumps(meta,sort_keys=True,indent=2).encode()
    return changed,meta


def write(folder,name,value):
    with (folder/name).open("x",encoding="utf8") as f:
        json.dump(value,f,indent=2,ensure_ascii=False,allow_nan=False)


def sweep(drawing,assets,ngspice,*,st_model=False,notify=update,expected=None):
    files,meta,study = pspice.prepare(drawing,assets,st_model=st_model)
    ensure(expected is None or meta["project"]==expected,"工程版本已变化")
    calc,spec = study["calculation"],study["spec"]
    old = calc["cout_nf"]
    ensure(old==study["selected"]["cout"]["nf"] and old in CAPS,"升压滤波档位与原设计不符")
    choices = [nf for nf in CAPS if nf>=old]
    root = Path(tempfile.mkdtemp(prefix="ripple-",dir="runs")).resolve()
    notify(f"复算目录 {root.name} · 原值和候选档分别计算全部端点",0,len(choices))
    def evaluate(nf):
        local,manifest = variant(files,meta,old,nf)
        path = root/str(nf)
        path.mkdir()
        for name,content in local.items():
            with (path/name).open("xb") as f:
                f.write(content)
        try:
            runs = pspice.adapted(ngspice,assets,local,manifest,study)
            write(path,"ngspice.json",dict(solver="ngspice-47",buck=load_step.RUNTIME,
                                          endpoints=runs,release_allowed=False))
            joint.check_electrical(spec,dict(calc,cout_nf=nf),study["manual"],runs)
        except (ValueError,RuntimeError,OSError) as exc:
            return dict(nf=nf,error=str(exc))
        return dict(nf=nf,endpoints=runs)
    rows = []
    with ThreadPoolExecutor(2) as pool:
        tasks = [pool.submit(evaluate,nf) for nf in choices]
        for i,task in enumerate(as_completed(tasks),1):
            row = task.result()
            notify(f"完成升压电容 {row['nf']/1000:g} µF",i,len(choices))
            rows.append(row)
    ensure(fingerprint(Path(drawing))==meta["project"],"复算期间原工程发生变化")
    return root,study,sorted(rows,key=lambda r:r["nf"])


def executable(exe):
    path = Path(exe)
    ensure(path.is_absolute() and path.is_file() and path.resolve().name.lower()=="psp_cmd.exe",
           "需要本机 Cadence psp_cmd.exe 的绝对路径")
    return path.resolve(strict=True)


def native_batch(exe,folder,files,manifest):
    """Use only a host-selected Cadence tool and exact locally rebuilt inputs."""
    command = executable(exe)
    for case in manifest["cases"]:
        for name,blob in files.items():
            f = folder/name
            ensure(f.resolve()==f and f.is_file() and f.stat().st_size==len(blob) and f.read_bytes()==blob,
                   "原生求解输入已变化 "+name)
        out = folder/(case["stem"]+".out")
        ensure(not out.exists() and not out.is_symlink(),"不能覆盖原生输出")
        try:
            result = subprocess.run([str(command),"-r",str(out.with_suffix(".cir"))],cwd=folder,
                                    stdin=subprocess.DEVNULL,capture_output=True,timeout=1800)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("原生求解超时，请检查本机许可和运行记录") from exc
        ensure(result.returncode==0 and out.is_file(),"未取得原生输出，请核对许可、批处理支持和运行记录")


def rank(spec,old,trials,*,native=False):
    """Use the highest ripple across every required endpoint and solver."""
    goal = spec["ripple_mv"]*(100-RESERVE)/100
    inputs = sorted({spec["in_mv"]/1000,spec["max_mv"]/1000})
    ensure(old in CAPS and [r["nf"] for r in trials]==[n for n in CAPS if n>=old],"电容候选缺失或重复")
    results = []
    for trial in trials:
        item = dict(nf=trial["nf"],eligible=False)
        results.append(item)
        if "error" in trial:
            item["error"] = trial["error"]
            continue
        runs = trial["endpoints"]
        ensure([r["vin"] for r in runs]==inputs,"缺少输入端点")
        values = [r["app"]*1000 for r in runs]
        ensure(all(isfinite(v) and v>0 for v in values),"升压纹波测量无效")
        currents = [-r["imax"] for r in runs]
        ensure(all(isfinite(v) and 0<v<=spec["available_ma"]/1000 for v in currents),
               "输入峰值无效或超过供电能力")
        item["adapted_peak_a"] = max(currents)
        item["adapted_mv"] = max(values)
        if native:
            evidence = trial.get("native",{}).get("endpoints",[])
            ensure([r["vin"] for r in evidence]==inputs,"原生工况不完整")
            peaks = []
            for point in evidence:
                full = [w for w in point["windows"] if w["rail"]=="a" and w["window"]=="full"]
                ensure(len(full)==1 and isfinite(full[0]["pp_mv"]) and full[0]["pp_mv"]>0,
                       "原生升压纹波缺失或重复")
                peaks.append(full[0]["pp_mv"])
            item["native_mv"] = max(peaks)
            values.extend(peaks)
            if not all(p["voltage_ok"] for p in evidence):
                item["error"] = "原生电压窗口或纹波超限"
        item["worst_mv"] = max(values)
        item["eligible"] = "error" not in item and max(values)<=goal
    chosen = next((r["nf"] for r in results if r["eligible"]),None)
    return dict(before_nf=old,proposed_nf=chosen,goal_mv=goal,ceiling_mv=spec["ripple_mv"],
                candidates=results,native_compared=native,release_allowed=False)


def optimize(drawing,assets,ngspice,*,st_model=False,command=None,compare=None,expected=None,notify=update):
    ensure(command is None or compare is None,"原生执行与读取已有输出不能混用")
    if command is not None:
        command = executable(command)
    if compare is not None:
        # Reject missing, changed or cross-trial files before running the longer
        # ngspice sweep. Re-read them at comparison time against the new reference.
        files,meta,study = pspice.prepare(drawing,assets,st_model=st_model)
        old = study["calculation"]["cout_nf"]
        for nf in CAPS:
            if nf>=old:
                local,m = variant(files,meta,old,nf)
                pspice.inspect(Path(compare).resolve()/str(nf),local,m,study)
    root,study,rows = sweep(drawing,assets,ngspice,st_model=st_model,expected=expected,notify=notify)
    files,meta,verified = pspice.prepare(drawing,assets,st_model=st_model)
    ensure(digest(verified)==digest(study),"优化期间设计记录发生变化")
    native = command is not None or compare is not None
    old = study["calculation"]["cout_nf"]
    for i,row in enumerate(rows):
        nf = row["nf"]
        local,m = variant(files,meta,old,nf)
        folder = root/str(nf)
        ensure((folder/"manifest.json").read_bytes()==local["manifest.json"],"优化期间工况发生变化")
        if not native:
            continue
        ensure("error" not in row,"参照仿真未通过，停止原生比较 "+str(row.get("error","")))
        notify(f"核对 PSpice · {nf/1000:g} µF",i,len(rows))
        if command is not None:
            native_batch(command,folder,local,m)
        else:
            folder = Path(compare).resolve()/str(nf)
        row["native"] = pspice.inspect(folder,local,m,study,reference=row["endpoints"])
        write(root/str(nf),"comparison.json",row["native"])
    plan = rank(study["spec"],old,rows,native=native)
    ensure(fingerprint(Path(drawing))==meta["project"],"原工程已变化")
    plan.update(project=meta["project"],rectifier=meta.get("rectifier"),folder=root.name)
    write(root,"plan.json",plan)
    return plan


def summary(plan):
    mode = "PSpice 原生输出与 ngspice 47 适配版" if plan["native_compared"] else "ngspice 47 适配版，未做原生对照"
    lines = [f"{mode} · 满载纹波目标 ≤ {plan['goal_mv']:g} mV"]
    for row in plan["candidates"]:
        value = f"{row['worst_mv']:.3f} mV" if "worst_mv" in row else "无有效测量"
        peak = (f" · ngspice 输入峰值 {row['adapted_peak_a']:.3f} A"
                if "adapted_peak_a" in row else "")
        lines.append((f"{row['nf']/1000:g} µF · 最差 {value}{peak} "+row.get("error","")).rstrip())
    nf = plan["proposed_nf"]
    lines.append("未找到通过全部筛查的档位。" if nf is None else
                 "原有电容已达到目标。" if nf==plan["before_nf"] else
                 f"建议升压输出电容由 {plan['before_nf']/1000:g} 改为 {nf/1000:g} µF。")
    lines.append("未写入原理图。请复核直流偏压下的有效容量、容差和封装。记录目录 "+plan["folder"])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing",type=Path)
    parser.add_argument("--ti-assets",type=Path)
    parser.add_argument("--st-model",action="store_true")
    parser.add_argument("--ngspice",type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--pspice-cmd",type=Path,help="本机具备批处理许可的 Cadence psp_cmd.exe")
    group.add_argument("--compare",type=Path,help="已有原生输出的完整电容扫描根目录")
    args = parser.parse_args()
    try:
        plan = optimize(args.drawing,args.ti_assets,args.ngspice,st_model=args.st_model,
                        command=args.pspice_cmd,compare=args.compare,
                        notify=lambda label,i,n:print(f"{i}/{n} {label}",flush=True))
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,IndexError) as exc:
        parser.exit(1,str(exc)+"\n")
    print(summary(plan))
    if plan["proposed_nf"] is None:
        parser.exit(2)


if __name__=="__main__":
    main()
