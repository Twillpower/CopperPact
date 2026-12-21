"""Replay a verified load step with the original TI buck library, without EDA."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from . import joint, load_step, ti_power
from .chat_revision import baseline
from .contract import digest
from .dual_dialog import screen
from .sheet import ensure
from .spice import executable


def replay(simulator,s,c,data,libs,target):
    v = target["vin"]
    result = dict(vin=v,library=load_step.LIB,passed=False)
    try:
        r = joint.simulate(simulator,s,c,data,libs,v,original=True)
        ensure(r["sha256"]==target["sha256"] and r["deck"]==target["deck"]
               and r["models"]==dict(target["models"],buck=load_step.LIB),
               "原文件对照与设计网表或模型不一致")
        result["measurements"] = {k:x for k,x in r.items() if k!="deck"}
        mv = round(v*1000)
        joint.check(dict(s,in_mv=mv,max_mv=mv),c,data,[r],original=True)
        result["passed"] = True
    except ValueError as exc:
        result["error"] = str(exc)[:200]
    return result


def check(folder,simulator,assets=None):
    _,_,_,study,_ = baseline(Path(folder))
    s,c,data = study["spec"],study["calculation"],study["manual"]
    ensure(s.get("mixed") and "step_pct" in s,"需要三路同步阶跃核验版")
    screen(s)
    path = executable(simulator)
    libs = {}
    for key,part in (("boost","TPS61040"),("ldo",f"TLV755{s['aux_mv']//100}P")):
        manual,libs[key] = ti_power.consult(part,s["aux_mv"],assets)
        ensure(digest(manual)==digest(data[key]),"原始手册或厂商模型与记录不符")
    libs["original"] = load_step.vendor(assets,original=True)
    # Verify the saved design before simulation. Never execute a saved deck.
    joint.check(s,c,data,c["joint"])
    def run(target):
        return replay(path,s,c,data,libs,target)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run,c["joint"]))
    return dict(endpoints=results,passed=all(row["passed"] for row in results),release_allowed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    parser.add_argument("--ngspice")
    parser.add_argument("--ti-assets")
    args = parser.parse_args()
    try:
        report = check(args.folder,args.ngspice,args.ti_assets)
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,IndexError) as exc:
        parser.exit(1,str(exc)+"\n")
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    if not report["passed"]:
        parser.exit(2,"原始降压模型对照未通过。\n")


if __name__=="__main__":
    main()
