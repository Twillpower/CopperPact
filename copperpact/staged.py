"""A normally off high-side branch controlled by reservoir voltage."""
from .contract import fields
from .electrical import PPM, _interval, _net, _num
from .reserve import _bank, _device, _resistor
from .sheet import ensure


def stage(item, nets, parts, values, resistances, voltage, spec):
    fields(item, ("switch comparator top bottom pull_up resistors threshold_uv leakage_na "
                  "overshoot_uv ron_uohm peak_limit_uw fault_limit_uw").split())
    pre, store = nets
    ground = _net(parts, spec["storage"][1])
    fet, (src, node, gate) = _device(item["switch"], parts, 3)
    comp, (supply, ret, sense, drive) = _device(item["comparator"], parts, 4)
    exclude = {pin.partition(".")[0] for name in ("charger","discharger","storage")
               for pin in spec[name]}
    ensure(src == supply == pre and ret == ground and gate == drive and
           len({pre,store,ground,node,gate,sense}) == 6 and fet != comp and
           not exclude.intersection({fet,comp}), "加速开关或比较器端点不符")
    top, bottom, pull = (item[k] for k in ("top","bottom","pull_up"))
    r1, r2 = _resistor(top,(store,sense),parts,values)
    b1, b2 = _resistor(bottom,(sense,ground),parts,values)
    _resistor(pull,(pre,gate),parts,values)
    a, b, smallest = _bank(item["resistors"], (node,store),parts,values)
    for net, owners in ((sense,{comp,top,bottom}), (gate,{comp,fet,pull}),
                        (node,{fet,*item["resistors"]})):
        actual = [k for k,p in parts.items() for n in p["pins"].values() if n==net]
        ensure(set(actual)==owners and len(actual)==len(owners), "加速支路存在未建模连接")
    lo, hi = _interval(item["threshold_uv"])
    # Include hysteresis and any slew during the response at both corners.
    error = r2 * _num(item["leakage_na"])/1000 + _num(item["overshoot_uv"])
    early = lo*(1+r1/b2) - error
    late = hi*(1+r2/b1) + error
    ensure(0 < early <= late < _num(spec["ready_uv"],1), "分段门限须低于储能就绪电压")
    fast, slow = resistances
    lower = 1/(1/fast + 1/a)
    upper = 1/(1/slow + 1/(b + _num(item["ron_uohm"],1)/PPM))
    delta = voltage-early
    first = voltage**2 / fast / PPM
    second = delta**2 / lower / PPM
    fault = voltage**2 / lower / PPM
    info = dict(early_uv=early, late_uv=late, parallel_min_ohm=lower, parallel_max_ohm=upper,
                first_peak_uw=first, second_peak_uw=second, second_peak_ma=delta/lower/1000,
                second_resistor_uw=delta**2/smallest/PPM, stuck_ma=voltage/lower/1000,
                stuck_uw=fault, stuck_resistor_uw=voltage**2/smallest/PPM)
    checks = dict(charge_peak_uw=_num(item["peak_limit_uw"],1)-max(first,second),
                  stuck_uw=_num(item["fault_limit_uw"],1)-fault,
                  stuck_resistor_uw=_num(spec["resistor_limit_uw"],1)-info["stuck_resistor_uw"])
    return info, checks
