"""Non-isolating diagnostic pulses during operation, with a shared current shunt."""
from .contract import fields
from .electrical import PPM, _interval, _limits, _net, _num
from .reserve import _bank, _device, _resistor
from .sheet import ensure


def _path(item, rule, parts, values, nets):
    feed, ground, _, store, _, _ = nets
    spec = rule["reserve"]
    q = spec["qualification"]
    test = q["load"]
    cpu, _ = _device(q["controller"],parts,3)
    sender, (trigger,) = _device([item["pulse"]], parts, 1)
    driver, (run, pulse, output, rail, ret) = _device(item["driver"], parts, 5)
    fet, (node, sense, gate) = _device(item["switch"], parts, 3)
    old, (heavy, shunt, other_gate) = _device(test["switch"], parts, 3)
    separate = {heavy,other_gate,shunt,pulse,run,output,node,gate}
    reserved = {_net(parts, pin) for pin in (*q["controller"], *q["clamp"],
                                            *spec["warning"]["permit"])}
    ensure(cpu == sender and len({driver,cpu,fet,old})==4 and
           (rail,ret) == (feed,ground) and trigger == pulse and
           run == _net(parts,rule["paths"]["stop"][0]) and sense==shunt and
           len(separate)==8 and not separate.intersection(nets) and
           not reserved.intersection({pulse,output,node,gate,shunt}),
           "在线检测须由运行和独立测试请求共同控制，且只共用采样端")
    _resistor(item["series"], (output,gate), parts, values)
    _resistor(item["pull_down"], (gate,ground), parts, values)
    fast, slow, smallest = _bank(item["resistors"], (store,node),parts,values)
    for net, owners in ((output,{driver,item["series"]}),
                        (gate,{fet,item["series"],item["pull_down"]}),
                        (node,{fet,*item["resistors"]})):
        attached = [k for k,p in parts.items() for pin in p["pins"].values() if pin==net]
        ensure(set(attached)==owners and len(attached)==len(owners), "在线支路存在未建模连接")
    lo, hi = _limits(values[test["shunt"]])
    rating = _num(spec["rating_uv"],1)
    resistance = slow + hi/1000 + _num(item["extra_uohm"],1)/PPM
    return fast+lo/1000, resistance, rating**2/smallest/PPM


def monitor(rule, parts, values, nets, charge_min):
    spec = rule["reserve"]
    item = spec["online"]
    fields(item, ("pulse driver switch series pull_down resistors extra_uohm resistor_limit_uw "
                  "current_ua idle_ua duration_us recover_us settle_us max_gap_us now_us "
                  "drop_uv error_uv residual_ua absent_nf samples").split())
    minimum, resistance, power = _path(item,rule,parts,values,nets)
    floor = _num(spec["ready_uv"],1)
    rating = _num(spec["rating_uv"],1)
    peak = rating / minimum
    error = _num(item["error_uv"])
    drop = _num(item["drop_uv"],1)
    low, high = _interval(item["current_ua"])
    idle = _num(item["idle_ua"])
    short, long = _interval(item["duration_us"])
    settle = _num(item["settle_us"],1)
    recover = _num(item["recover_us"],1)
    limit = _num(item["max_gap_us"],1)
    now = _num(item["now_us"],1)
    ensure(idle < low and 0 < settle < short and long+recover < limit and 2*error < drop < floor,
           "在线检测电流、压差或时间窗口不可分辨")
    samples = item["samples"]
    ensure(type(samples) is list and 2 <= len(samples) <= 10000, "在线检测需要连续记录")

    # With no pack attached, residual capacitance may still be fed by
    # the fastest charging path. Bound the last part of the decay using
    # the smallest net discharge current at a distinguishable voltage.
    source = _interval(rule["transfer"]["selector"]["primary_uv"])[1]
    stray = _num(item["residual_ua"])
    target = floor - 2*error
    current = target/resistance - max(0, source-target)/charge_min - stray
    absent = _num(item["absent_nf"], 1)
    storage = nets[3]
    pre = _net(parts,spec["charger"][1])
    caps = [ref for ref,p in parts.items() if len(p["pins"])==2 and
            set(p["pins"].values()) in ({storage,nets[1]},{pre,nets[1]})
            and ref!=spec["storage"][0].partition(".")[0]]
    ensure(all(k in values for k in caps) and
           sum(_limits(values[k])[1] for k in caps if values[k]["unit"]=="nF") <= absent,
           "未覆盖储能包缺失时的剩余电容")
    computed = dict(online_peak_ua=peak, online_resistor_uw=power, online_count=len(samples),
                    absent_uv=resistance*(source+charge_min*stray)/(resistance+charge_min))
    margins = dict(online_peak_ua=high-peak, online_min_ua=floor/resistance-low,
                   online_resistor_uw=_num(item["resistor_limit_uw"],1)-power,
                   absent_uv=target-computed["absent_uv"], absent_us=-settle)
    if current > 0:
        elapsed = absent*(rating-target)/(1000*current)
        computed["absent_us"] = elapsed
        margins["absent_us"] = settle-elapsed

    def check(name, margin):
        margins[name] = min(margins.get(name,margin), margin)

    previous = 0
    deepest = 0
    for row in samples:
        fields(row, ("start_us width_us sample_us recovery_us before_uv loaded_uv after_uv "
                     "current_ua off_ua connected valid").split())
        start, width, when, recovery = (_num(row[k]) for k in
                                        ("start_us","width_us","sample_us","recovery_us"))
        end = start + width + recovery
        ensure(start >= previous and end <= now, "在线检测记录重叠或超前")
        before, loaded, after = (_num(row[k]) for k in ("before_uv","loaded_uv","after_uv"))
        lo, hi = _interval(row["current_ua"])
        ensure(type(row["connected"]) is bool and type(row["valid"]) is bool,
               "在线路径及证据状态须为布尔值")
        check("online_connected", 0 if row["connected"] and row["valid"] else -1)
        check("online_gap_us", limit-(end-previous))
        check("online_width_us", min(width-short,long-width))
        check("online_sample_us", min(when-settle,width-when-1,recover-recovery,recovery-1))
        check("online_current_ua", min(lo-low,high-hi,idle-_num(row["off_ua"])))
        # The measurement interval must intersect the physical current
        # range at this loaded voltage, even if it fits the policy window.
        check("online_load_ua", min(hi-(loaded-error)/resistance, (loaded+error)/minimum-lo))
        check("online_floor_uv", min(before-drop,loaded,after)-error-floor)
        check("online_rating_uv", rating-max(before,loaded,after)-error)
        excursion = max(before,loaded,after)-min(before,loaded,after) + 2*error
        deepest = max(deepest,excursion)
        check("online_drop_uv",drop-excursion)
        previous = end
    computed.update(online_age_us=now-previous,online_excursion_uv=deepest)
    margins["online_age_us"] = limit-computed["online_age_us"]
    return computed,margins
