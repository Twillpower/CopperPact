"""Check an unmodified DBV LDO transient model against a separate reference point."""
import argparse
import json

from . import dual_spice, ti_power
from .sheet import ensure


def check(mv,simulator,folder=None):
    ensure(type(mv) is int and 2500<=mv<5000 and mv%100==0,"需要可核对的固定输出毫伏数")
    manual,lib = ti_power.consult(f"TLV755{mv//100}P",mv,folder)
    meta = manual["model"]
    ensure(manual["edition"]=="SBVS320D" and manual["order"].endswith("DBVR") and
           manual["cin_nf"]==manual["cout_nf"]==1000 and meta["runtime"]==meta["original"],
           "档位、测试条件或原始模型不匹配")
    # SBVS320D §5.5 p.5. Nominal VIN at the source, 0.1 ohm series fixture.
    vin = (mv+500)/1000
    r = dual_spice.simulate(simulator,dict(aux_ma=1),dict(local_nf=1000),
                            dict(ldo=manual),dict(ldo=lib),"ldo",vin)
    ensure(r["version"]=="47" and abs(r["vearly"]-r["vmean"])<mv*3e-6,
           "需 ngspice 47 且达到稳态")
    return dict(order=manual["order"],manual=manual["url"],model=meta,nominal_mv=mv,
                error_pct=round((r["vmean"]*1000-mv)*100/mv,5),
                within_one_percent=mv*.99<=1000*r["vmin"]<=1000*r["vmax"]<=mv*1.01,
                simulation=r,release_allowed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("millivolts",type=int)
    parser.add_argument("--ngspice")
    parser.add_argument("--ti-assets")
    args = parser.parse_args()
    try:
        report = check(args.millivolts,args.ngspice,args.ti_assets)
    except (ValueError,OSError,RuntimeError) as exc:
        parser.exit(1,str(exc)+"\n")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if not report["within_one_percent"]:
        parser.exit(2,"原始 LDO 模型超出参考精度区间，需独立复核。\n")


if __name__=="__main__":
    main()
