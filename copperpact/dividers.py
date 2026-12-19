"""Independent DC limits for explicitly declared, unloaded resistor dividers."""
import re
from decimal import Decimal
from .contract import fields, string


def require(ok, why):
    if not ok:
        raise ValueError(why)


def _integer(v, low, high):
    require(type(v) is int and low <= v <= high, "分压参数应为范围内的整数")
    return v


def validate(specs, parts):
    """Never infer a value from a part number. Use independent BOM assertions."""
    require(type(specs) is list and 1 <= len(specs) <= 32, "需要逐路分压断言")
    by_ref = {p["ref"]: p for p in parts.values()}
    used, taps, values, results = set(), set(), {}, []
    for spec in specs:
        fields(spec, ("input", "tap", "return", "upper", "lower", "input_max_mv", "tap_limit_mv"))
        source, tap, ground = (spec[k] for k in ("input", "tap", "return"))
        for net in (source, tap, ground):
            string(net, 40)
        require(len({source, tap, ground}) == 3 and tap not in taps, "分压网络或抽头重复")
        taps.add(tap)
        vin = _integer(spec["input_max_mv"], 1, 10**9)
        limit = _integer(spec["tap_limit_mv"], 1, 10**9)
        arms = []
        for side, other, sign in (("upper",source,-1), ("lower",ground,1)):
            arm = spec[side]
            fields(arm, ("ref", "code", "ohms", "tolerance_ppm"))
            ref, code = arm["ref"], arm["code"]
            string(ref, 40)
            string(code, 40)
            part = by_ref.get(ref)
            require(ref not in used and part and part["code"] == code and
                    len(part["pins"]) == 2 and set(part["pins"]) == {tap,other},
                    "分压器件重复、料号或所接网络不符 " + ref)
            used.add(ref)
            ohms = _integer(arm["ohms"], 1, 10**12)
            ppm = _integer(arm["tolerance_ppm"], 0, 999999)
            require(values.setdefault(code, (ohms,ppm)) == (ohms,ppm), "同一物料阻值或容差冲突")
            arms.append((ohms,ohms*(1000000+sign*ppm)))
        (upper, umin), (lower, lmax) = arms
        # Compare the unrounded rational value. Round only the displayed bound up.
        worst = (vin*lmax + umin+lmax-1)//(umin+lmax)
        require(worst <= limit, f"分压输出 {tap} 上界 {worst} mV 超过 {limit} mV")
        results.append(dict(tap=tap, nominal_uv=vin*1000*lower//(upper+lower), max_mv=worst,
                            limit_mv=limit))
    return results


def verify_labels(specs, observed, names):
    """Check resolved editor labels against the independent values after a save."""
    actual, by_ref = {}, {p["ref"]:p["primitive"] for p in observed["parts"]}
    for spec in specs:
        for key in ("upper","lower"):
            arm = spec[key]
            ref = arm["ref"]
            label = names.get(by_ref.get(ref))
            m = re.fullmatch(r"([0-9]{1,13}(?:\.[0-9]{1,9})?)\s*([kKM]?)(?:Ω|[Oo]hm)", label.strip()) if isinstance(label,str) else None
            require(m and Decimal(m[1])*{"":1,"k":1000,"K":1000,"M":1000000}[m[2]] == arm["ohms"],
                    "分压电阻回读值未知或不符 " + ref)
            actual[ref] = label
    return actual
