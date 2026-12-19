"""Bounded static, load-step and sequencing checks against a physical pin ledger."""
from fractions import Fraction as F
from itertools import product
import re

from .contract import digest, fields, string
from .folio import _physical
from .sheet import ensure

PPM = 1_000_000


def _num(value, low=0, high=10**12):
    ensure(type(value) is int and low <= value <= high, "量值需要范围内的整数")
    return F(value)


def _interval(pair):
    ensure(type(pair) is list and len(pair)==2, "需要上下界")
    lo, hi = map(_num, pair)
    ensure(lo<=hi, "上下界颠倒")
    return lo, hi


def _names(values):
    ensure(type(values) is list and values, "需要非空列表")
    for item in values:
        string(item)
    ensure(len(values)==len(set(values)), "名称重复")
    return values


def _limits(item):
    value = _num(item["nominal"], 1)
    tolerance = _num(item["initial_ppm"], 0, PPM-1)
    drift = _num(item["drift_ppm"], 0, PPM-1)
    error = (tolerance + drift) / PPM
    ensure(error < 1, "元件公差与漂移超限")
    return value*(1-error), value*(1+error)


def _actual(folder, design, values):
    """Use only the original, closed EDA run, including dynamic component defaults."""
    from .folio_guard import _evidence, _snapshot
    from .pageguard import device_attributes
    from .workspace import run_folder, files_of, fingerprint
    root = run_folder(folder)
    job, receipt, report = _evidence(root)
    ensure({k:job[k] for k in design}==design, "重开证据与当前设计不同")
    stamp, _, groups = _snapshot(root, job, receipt)
    n = len(groups)
    ensure(stamp==report["project_sha256"], "工程在核验后发生变化")
    files = files_of(root, pages=n)
    evidence = {}
    factors = {"":1, "k":1000, "M":10**6, "p":F(1,1000), "n":1, "u":1000, "µ":1000, "μ":1000}
    for i, ids in enumerate(receipt["units"],1):
        name = job["pages"][i-1]["name"]
        raw, = [v for k,v in files.items() if k.endswith("/"+name+".esch2")]
        defaults = device_attributes(raw)
        for ref, owner in ids.items():
            if ref not in values:
                continue
            attrs = {}
            for head, item in groups[i][owner].values():
                if head["type"]=="ATTR" and item.get("parentId")==owner:
                    key = item["key"]
                    ensure(key not in attrs, "属性重复 " + ref)
                    attrs[key] = item.get("value")
            props = dict(defaults[attrs["Device"]])
            props.update({k:v for k,v in attrs.items() if v is not None})
            unit = values[ref]["unit"]
            pattern = r"([0-9]+(?:\.[0-9]+)?)\s*" + (r"([mkM]?)Ω" if unit!="nF" else r"([pnuµμ])F")
            m = re.fullmatch(pattern, props.get("Value") or "")
            t = re.fullmatch(r"±([0-9]+(?:\.[0-9]+)?)%", props.get("Tolerance") or "")
            ensure(m and t and props.get("Supplier Part")==design["parts"][ref]["code"],
                   "缺原生料号、数值或容差 " + ref)
            multiplier = F(1,1000) if m[2]=="m" else factors[m[2]]
            evidence[ref]=(F(m[1])*multiplier*(1000 if unit=="mohm" else 1), F(t[1])*10_000)
    ensure(evidence.keys()==values.keys() and fingerprint(root,pages=n)==stamp, "未覆盖元件或工程读回期间变化")
    return evidence,stamp


def _cap_bank(rule, values, parts):
    """Bound local usable capacitance and the entire directly connected bank."""
    required = "id kind source rail return supply_pin return_pin local derating_ppm min_local_nf"
    optional = {"remote", "shunts", "startup", "max_total_nf"}
    fields(rule, set(required.split()) | (optional & rule.keys()))
    ensure("startup" in rule or "max_total_nf" in rule, "缺少总容量上限或启动约束")
    rail, ground = rule["rail"], rule["return"]
    supply, ret = rule["supply_pin"], rule["return_pin"]
    for name in (rail, ground, supply, ret):
        string(name)
    ref = supply.partition(".")[0]
    ensure(rail != ground and ref == ret.partition(".")[0] and ref not in values
           and _net(parts, supply) == rail and _net(parts, ret) == ground,
           "电容组供回端点不符")
    local = _names(rule["local"])
    remote = _names(rule["remote"]) if "remote" in rule else []
    shunts = _names(rule["shunts"]) if "shunts" in rule else []
    members = _names(local + remote + shunts)
    connected = {name for name, item in parts.items()
                 if len(item["pins"]) == 2 and set(item["pins"].values()) == {rail, ground}}
    ensure(connected == set(members), "跨接电源和回流的两端器件不符 " +
           ", ".join(sorted(connected.symmetric_difference(members))))
    for name in members:
        unit = "ohm" if name in shunts else "nF"
        ensure(name in values and values[name]["unit"] == unit, "电容组数值缺失或单位不符 " + name)

    # Do not credit a reduction under bias when bounding cold-start current.
    lower = sum(_limits(values[name])[0] for name in local)
    effective = lower * (1 - _num(rule["derating_ppm"], 0, PPM-1) / PPM)
    total = sum(_limits(values[name])[1] for name in local + remote)
    computed = dict(local_min_nf=effective, total_max_nf=total)
    margins = dict(local_nf=effective - _num(rule["min_local_nf"], 1))
    if "max_total_nf" in rule:
        margins["total_nf"] = _num(rule["max_total_nf"], 1) - total
    if "startup" in rule:
        start = rule["startup"]
        keys = ["slew_v_s", "load_ua", "limit_ua"]
        if "source_uv" in start or "limit_mw" in start:
            keys += ["source_uv", "limit_mw"]
        fields(start, keys)
        charge = total * _num(start["slew_v_s"], 1) / 1000
        current = charge + _num(start["load_ua"])
        computed.update(charge_ua=charge, startup_ua=current)
        margins["startup_ua"] = _num(start["limit_ua"], 1) - current
        if "source_uv" in start:
            power = current * _num(start["source_uv"], 1) / 10**9
            computed["startup_mw"] = power
            margins["startup_mw"] = _num(start["limit_mw"], 1) - power
    return computed, margins


def _rail_budget(rule, values, rails, returns, parts):
    """Estimated envelope at the load, using only caller-supplied upper bounds."""
    required = ("id kind source rail load return_load capacitors derating_ppm min_cap_nf "
                "supply_uohm return_uohm load_ma esr_uohm esl_ph rise_ns fall_ns "
                "response_ns static_uv transient_uv").split()
    fields(rule, set(required) | ({"ripple_peak_uv","dc_max_ma"} & rule.keys()))
    name = rule["rail"]
    string(name)
    ensure(name in rails, "缺少负载所用的反馈电源")
    ground = returns[name]
    supply = _names(rule["load"])
    returns_to_source = _names(rule["return_load"])

    def owners(endpoints, target):
        ensure(all(_net(parts, endpoint)==target for endpoint in endpoints), "负载脚网络不符 " + target)
        return {endpoint.partition(".")[0] for endpoint in endpoints}

    loads = owners(supply, name)
    ensure(loads == owners(returns_to_source, ground) and loads.isdisjoint(values),
           "负载供回路径对象不一致或与参数元件重复")
    raw = F(0)
    for ref in _names(rule["capacitors"]):
        ensure(ref in values and values[ref]["unit"]=="nF", "缺少电容量 " + ref)
        ensure(set(parts[ref]["pins"].values())=={name,ground}, "储能电容接线不符 " + ref)
        raw += _limits(values[ref])[0]
    effective = raw * (1 - _num(rule["derating_ppm"], 0, PPM-1)/PPM)
    low, high = _interval(rule["load_ma"])
    ensure(high > low, "负载阶跃应大于零")
    step = high - low
    dc = _num(rule["dc_max_ma"],1) if "dc_max_ma" in rule else high
    ensure(dc>=high, "静态最大电流未覆盖负载阶跃")
    drop = dc * (_num(rule["supply_uohm"]) + _num(rule["return_uohm"])) / 1000
    lo, hi = rails[name]
    lo -= drop  # No credit for wiring drop when testing the upper voltage limit.
    esr = step * _num(rule["esr_uohm"],1) / 1000
    inductance = _num(rule["esl_ph"],1)
    response = rule["response_ns"]
    ensure(type(response) is list and len(response)==2, "分别给出加载和卸载响应时间")

    def excursion(edge, recovery):
        # mA*pH/ns = µV and mA*ns/nF = mV. The maximum slope and
        # full-step charge bounds are independent for each direction.
        spike = step * inductance / _num(edge,1)
        charge = step * _num(recovery,1) * 1000 / effective
        return spike, charge, esr + spike + charge

    rising, deficit, dip = excursion(rule["rise_ns"], response[0])
    falling, surplus, peak = excursion(rule["fall_ns"], response[1])
    ripple = _num(rule.get("ripple_peak_uv",0))
    lowest, highest = lo - dip - ripple, hi + peak + ripple
    nominal_low, nominal_high = _interval(rule["static_uv"])
    pulse_low, pulse_high = _interval(rule["transient_uv"])
    ensure(nominal_low>0 and pulse_low>0, "电压下限应大于零")
    return {
        "effective_nf":effective, "drop_uv":drop, "step_ma":step, "esr_uv":esr,
        "rise_esl_uv":rising, "fall_esl_uv":falling,
        "deficit_uv":deficit, "surplus_uv":surplus,
        "dip_uv":dip, "overshoot_uv":peak, "ripple_peak_uv":ripple,
        "static_min_uv":lo, "static_max_uv":hi,
        "transient_min_uv":lowest, "transient_max_uv":highest,
    }, {
        "capacitance_nf":effective-_num(rule["min_cap_nf"],1),
        "static_low_uv":lo-nominal_low, "static_high_uv":nominal_high-hi,
        "transient_low_uv":lowest-pulse_low, "transient_high_uv":pulse_high-highest,
    }


def _selector(item, mux, ground, parts, values):
    """Compare two unloaded divider taps over the same input bounds as the gap."""
    spec = item["selector"]
    fields(spec, ("primary", "backup", "primary_uv", "backup_max_uv",
                  "offset_uv", "noise_uv", "sense_uv"))
    pre, backup = item["pre_uv"], item["backup_uv"]
    normal, maximum = _interval(spec["primary_uv"])
    standby = _num(spec["backup_max_uv"], 1)
    ensure(pre < normal and backup <= standby, "选源范围与切换触发电压不符")
    floor, ceiling = _interval(spec["sense_uv"])
    offsets = spec["offset_uv"]
    ensure(type(offsets) is list and len(offsets)==2, "应分别给出主优先及备用接管偏移")
    priority, takeover = map(_num, offsets)
    noise = _num(spec["noise_uv"])
    measured, margins = {}, {}
    used = {p.partition(".")[0] for role in ("primary","backup") for p in item[role]}

    def divider(role):
        branch = spec[role]
        fields(branch, ("top", "bottom", "sense", "leakage_na"))
        sense = branch["sense"]
        string(sense)
        ensure(sense.partition(".")[0]==mux, "比较端未接同一选择器 " + role)
        tap = _net(parts, sense)
        source = _net(parts, item[role][0])
        count = sum(net==tap for part in parts.values() for net in part["pins"].values())
        ensure(tap not in (source,ground) and count==3,
               "分压中点应仅连接两臂和一个比较脚 " + role)
        bounds = []
        for arm, terminal in (("top",source), ("bottom",ground)):
            ref = branch[arm]
            string(ref)
            ensure(ref not in used and ref in values and values[ref]["unit"]=="ohm",
                   "选源分压电阻缺失、单位错误或重复 " + ref)
            used.add(ref)
            ensure(set(parts[ref]["pins"].values())=={terminal,tap}, "选源电阻接线不符 " + ref)
            bounds.append(_limits(values[ref]))
        leak = _num(branch["leakage_na"])/1000  # µA × Ω = µV

        def voltage(v):
            # Linear-fractional in each resistance, so all extrema are at corners.
            samples = [(v+i*a)*b/(a+b) for a,b,i in product(*bounds, (-leak,leak))]
            return min(samples), max(samples)

        return voltage

    primary_tap, backup_tap = divider("primary"), divider("backup")
    primary_min, trigger_max = primary_tap(pre)
    normal_min, _ = primary_tap(normal)
    _, primary_max = primary_tap(maximum)
    backup_min, _ = backup_tap(backup)
    _, backup_max = backup_tap(standby)
    for role, lowest, highest in (("primary",primary_min,primary_max),
                                  ("backup",backup_min,backup_max)):
        measured[role+"_sense_min_uv"] = lowest
        measured[role+"_sense_max_uv"] = highest
        margins[role+"_sense_low_uv"] = lowest - floor
        margins[role+"_sense_high_uv"] = ceiling - highest

    measured.update(normal_sense_min_uv=normal_min, trigger_sense_max_uv=trigger_max)
    # Worst errors can have opposite signs on the two independent dividers.
    margins.update(priority_uv=normal_min-backup_max-priority-noise,
                   takeover_uv=backup_min-trigger_max-takeover-noise)
    return measured, margins


def _transfer(item, paths, parts, values, load):
    keys = ("primary backup pre_uv backup_uv minimum_uv path_uohm current_ma "
            "capacitors derating_ppm gap_ns esr_uohm reserve_uv").split()
    fields(item, set(keys) | ({"min_margin_uv","selector","status_pin"} & item.keys()))
    def owners(pair):
        return {pin.partition(".")[0] for pin in pair}

    status = [item["status_pin"]] if "status_pin" in item else paths["fault"]
    muxes = owners(paths["feed"]) & owners(status)
    ensure(len(muxes)==1, "保持供电和源状态需要指向同一选择器")
    selector, = muxes
    feed = _net(parts,paths["feed"][0])
    ground = _net(parts,paths["return"][0])
    ensure(ground in parts[selector]["pins"].values(), "切换器回流未接通")
    nets = {_net(parts, pair[0]) for pair in paths.values()}
    sources = set()
    for role in ("primary","backup"):
        pair = _names(item[role])
        devices = owners(pair)
        ensure(len(pair)==2 and len(devices)==2 and selector in devices, "切换器输入端点不符")
        net = _net(parts,pair[0])
        ensure(net==_net(parts,pair[1]) and net not in nets, "两路输入必须独立且接通")
        nets.add(net)
        sources.update(devices-{selector})
    ensure(len(sources)==2, "主备输入共用源器件")
    cap = F(0)
    for ref in _names(item["capacitors"]):
        ensure(values[ref]["unit"]=="nF" and set(parts[ref]["pins"].values())=={feed,ground},
               "输出切换电容归属错误 " + ref)
        cap += _limits(values[ref])[0]
    cap *= 1-_num(item["derating_ppm"],0,PPM-1)/PPM
    current = _num(item["current_ma"],1)
    target = _num(item["minimum_uv"],1)
    path = current*_num(item["path_uohm"],1)/1000
    step = current*_num(item["esr_uohm"],1)/1000
    gap = current*_num(item["gap_ns"],1)*1000/cap
    extra = _num(item["reserve_uv"])
    trough = _num(item["pre_uv"],1)-path-gap-step-extra
    after = _num(item["backup_uv"],1)-path-extra
    measured = dict(buffer_nf=cap, path_drop_uv=path, gap_drop_uv=gap, esr_drop_uv=step,
                    transfer_min_uv=trough, backup_min_uv=after)
    margins = dict(transfer_uv=trough-target, backup_uv=after-target,
                   current_budget_mw=current*target/PPM-load)
    if "min_margin_uv" in item:
        minimum = _num(item["min_margin_uv"])
        margins.update(transfer_margin_uv=trough-target-minimum,
                       backup_margin_uv=after-target-minimum)
    if "selector" in item:
        readings, limits = _selector(item, selector, ground, parts, values)
        measured.update(readings)
        margins.update(limits)
    return measured, margins


def _hold_up(rule, timings, parts, values):
    """Start the energy clock at input failure, before the common fault event."""
    keys = ("id kind source sequence paths detect_max_us reset_max_us stop_us "
            "reset_lead_us discharge_us hold_min_us load_max_mw limit_mw usable_uj").split()
    fields(rule, set(keys) | ({"transfer", "reserve"} & rule.keys()))
    string(rule["sequence"])
    ensure(rule["sequence"] in timings, "应先给出关断时序")
    sequence, periods = timings[rule["sequence"]]
    paths = rule["paths"]
    fields(paths, ("feed","return","fault","reset","stop"))
    nets = set()
    endpoints = {}
    for role, pair in paths.items():
        ensure(len(_names(pair))==2, "保持路径应给出两个端点")
        endpoints[role] = {p.partition(".")[0] for p in pair}
        ensure(len(endpoints[role])==2, "保持路径应跨接两个物理对象 " + role)
        net = _net(parts, pair[0])
        ensure(net==_net(parts, pair[1]) and net not in nets, "冗余或断开的保持路径 " + role)
        nets.add(net)
    controllers = endpoints["feed"] & endpoints["return"] & endpoints["stop"]
    ensure(len(controllers)==1, "供电、回流与关断请求必须指向同一时序控制器")
    controller, = controllers
    controller_pins = list(parts[controller]["pins"].values())
    ground = _net(parts, paths["return"][0])
    for rail, path in sequence["paths"].items():
        controls = {_net(parts, p) for edge in path for p in edge
                    if p.partition(".")[0]==controller}
        ensure(len(controls)>=2, "时序控制器缺使能或状态路径 " + rail)
        nets.update(controls)
    for ref in (sequence["blank"], *sequence["delays"]):
        terminals = set(parts[ref]["pins"].values())
        ensure(len(terminals)==2 and ground in terminals and None not in terminals and
               (terminals & nets)=={ground}, "定时电容回流或网络不符 " + ref)
        timing_net, = terminals - {ground}
        ensure(controller_pins.count(timing_net)==1, "定时电容未接独立控制脚 " + ref)
        if "parallel" in sequence:
            expected = {ref, *sequence["parallel"].get(ref, [])}
            attached = {key for key, part in parts.items() if key != controller
                        and timing_net in part["pins"].values()}
            ensure(expected == attached, "定时支路覆盖不完整 " + ref)
        nets.update(terminals)

    first, last = _interval(rule["stop_us"])
    reset = _num(rule["reset_max_us"])
    start = _num(rule["detect_max_us"]) + last
    load = _num(rule["load_max_mw"],1)
    discharge = rule["discharge_us"]
    down = sequence["down"]
    fields(discharge, down)
    margins = {"reset_lead_us":first-reset-_num(rule["reset_lead_us"],1)}
    # A delay between two starts is used between the same two stops in
    # reverse. The last rail has no such delay and needs extra hold time.
    for rail, (shortest, _) in zip(down[:-1], reversed(periods)):
        margins["discharge_us."+rail] = shortest - _num(discharge[rail],1)
    disable = start + sum(longest for _,longest in periods)
    duration = disable + _num(discharge[down[-1]],1)
    energy = load * duration / 1000  # mW * µs -> µJ
    margins.update(hold_us=_num(rule["hold_min_us"])-duration,
                   power_mw=_num(rule["limit_mw"])-load,
                   energy_uj=_num(rule["usable_uj"])-energy)
    results = {
        "reset_lead_us":first-reset, "shutdown_start_max_us":start,
        "last_disable_max_us":disable, "required_hold_us":duration,
        "required_energy_uj":energy,
    }
    if "transfer" in rule:
        if "status_pin" in rule["transfer"]:
            ensure("qualification" in rule["reserve"], "间接报警须核对完整的监控链")
        measured, limits = _transfer(rule["transfer"], paths, parts, values, load)
        results.update(measured)
        margins.update(limits)
    if "reserve" in rule:
        from .reserve import evaluate
        measured, limits = evaluate(rule, values, parts, results["buffer_nf"], duration)
        results.update(measured)
        margins.update(limits)
    return results, margins


def _evaluate(rule, values, rails, parts, returns, timings):
    """Integers at the boundary, exact rationals for every acceptance decision."""
    kind = rule["kind"]
    def schema(keys):
        fields(rule, ["id","kind","source",*keys.split()])
    def limits(ref, unit="ohm"):
        string(ref)
        ensure(ref in values and values[ref]["unit"]==unit, "元件数值或单位缺失 " + ref)
        return _limits(values[ref])
    def pair(ref, a, b):
        ensure(a!=b and set(parts[ref]["pins"].values())=={a,b}, "电阻网络归属不符 " + ref)
    def rail():
        string(rule["rail"])
        ensure(rule["rail"] in rails, "未声明受监控电源")
        return rails[rule["rail"]]
    if kind=="cap_bank":
        return _cap_bank(rule, values, parts)
    if kind=="power_heat":
        from .power_heat import evaluate
        return evaluate(rule, values, parts)
    if kind=="rail_budget":
        return _rail_budget(rule, values, rails, returns, parts)
    if kind=="hold_up":
        return _hold_up(rule, timings, parts, values)
    if kind=="feedback":
        schema("rail sense return top bottom reference_uv bias_na window_uv")
        name, sense, ground = (rule[k] for k in ("rail","sense","return"))
        for key in (name,sense,ground):
            string(key)
        ensure(len({name,sense,ground})==3 and name not in rails, "反馈网络重复")
        a,b = limits(rule["top"])
        c,d = limits(rule["bottom"])
        pair(rule["top"],name,sense)
        pair(rule["bottom"],sense,ground)
        ref_min,ref_max = _interval(rule["reference_uv"])
        low,high = _interval(rule["window_uv"])
        ensure(ref_min>0 and low>0, "电源下限须为正")
        bias_uv = _num(rule["bias_na"])*b/1000
        lo,hi = ref_min*(1+a/d)-bias_uv,ref_max*(1+b/c)+bias_uv
        rails[name]=(lo,hi)
        returns[name]=ground
        return {"minimum_uv":lo,"maximum_uv":hi}, {"low_uv":lo-low,"high_uv":high-hi}
    if kind=="supervisor":
        schema("rail falling_uv hysteresis_ppm operating_min_uv reserve_uv")
        lo,_ = rail()
        fall_min,fall_max = _interval(rule["falling_uv"])
        rise = fall_max*(1+_num(rule["hysteresis_ppm"],0,PPM)/PPM)
        return {"release_max_uv":rise,"headroom_uv":lo-rise}, {
            "release_uv":lo-rise-_num(rule["reserve_uv"]),
            "assert_uv":fall_min-_num(rule["operating_min_uv"],1)}
    if kind=="logic":
        schema("rail high_min_uv low_max_uv high_ratio_ppm low_ratio_ppm")
        lo,hi = rail()
        vih = _num(rule["high_ratio_ppm"],1,PPM)
        vil = _num(rule["low_ratio_ppm"],0,PPM)
        ensure(vih>vil, "逻辑门限不相容")
        return {}, {"high_uv":_num(rule["high_min_uv"])-hi*vih/PPM,
                    "low_uv":lo*vil/PPM-_num(rule["low_max_uv"])}
    if kind=="dissipation":
        schema("resistor peak_uv allowed_uw")
        rmin,_ = limits(rule["resistor"])
        maximum = _num(rule["peak_uv"],1)**2/(rmin*PPM)
        return {"maximum_uw":maximum},{"power_uw":_num(rule["allowed_uw"],1)-maximum}
    if kind=="divider":
        schema("series upper lower bleed switch full_scale_uv switch_mohm clamp_na on_na off_na range_uv off_max_uv")
        names = _names([rule[k] for k in ("series","upper","lower","bleed")])
        bounds = [limits(ref) for ref in names]
        # A series chain feeds a shunt, followed by a switch and another shunt.
        def terminals(ref):
            nets = set(parts[ref]["pins"].values())
            ensure(len(nets)==2 and None not in nets, "分压支路不完整 " + ref)
            return nets
        series, upper, lower, bleed = map(terminals,names)
        def common(left, right):
            ensure(len(left & right)==1, "分压节点不唯一")
            return next(iter(left & right))
        shared = common(lower,bleed)
        taps = _names(rule["switch"])
        ensure(len(taps)==2, "开关需要两个端点")
        before, after = (_net(parts,t) for t in taps)
        ensure(common(upper,lower)==before and after in bleed and
               len({shared,before,after,common(series,upper)})==4 and
               len(series | upper | lower | bleed)==5, "分压或开关通路不符")
        source = _num(rule["full_scale_uv"],1)
        ron = _num(rule["switch_mohm"])/1000
        clamp,on = _num(rule["clamp_na"])/1000,_num(rule["on_na"])/1000
        # The clamp lies between series and upper. The load is after the switch.
        samples = []
        for s,u,l,b,r,i,j in product(*bounds,(0,ron),(0,clamp),(-on,on)):
            conductance = 1/(s+u) + 1/l + 1/(b+r)
            samples.append(((source-i*s)/(s+u)-j)/conductance*b/(b+r))
        lo,hi = min(samples),max(samples)
        off = _num(rule["off_na"])*bounds[-1][1]/1000
        floor,ceiling = _interval(rule["range_uv"])
        return {"minimum_uv":lo,"maximum_uv":hi,"unpowered_uv":off}, {
            "low_uv":lo-floor,"high_uv":ceiling-hi,"unpowered_uv":_num(rule["off_max_uv"])-off}
    if kind=="sequence":
        schema("up down required blank delays us_per_nf timer_ppm paths" +
               (" parallel" if "parallel" in rule else ""))
        up,down,required = (_names(rule[k]) for k in ("up","down","required"))
        ensure(len(up)>=2 and set(up)==set(down)==set(required) and set(up)<=rails.keys(),
               "时序未覆盖声明的电源")
        paths = rule["paths"]
        fields(paths, up)
        # Evidence for each stage includes its physical enable and status paths.
        edges = set()
        for rail_name in up:
            path = paths[rail_name]
            ensure(type(path) is list and len(path)>=2, "缺少控制或返回路径")
            nets = set()
            for edge in path:
                ensure(len(_names(edge))==2 and _net(parts,edge[0])==_net(parts,edge[1]),
                       "时序端点未连通 " + rail_name)
                key = frozenset(edge)
                ensure(key not in edges, "时序证据重复 " + rail_name)
                edges.add(key)
                nets.add(_net(parts,edge[0]))
            ensure(len(nets)>=2, "时序控制和状态不可共用一条网络 " + rail_name)
        delays = _names(rule["delays"])
        ensure(len(delays)==len(up)-1 and rule["blank"] not in delays, "阶段延时数量或标识不符")
        parallel = rule.get("parallel", {})
        ensure(type(parallel) is dict and parallel.keys() <= set(delays+[rule["blank"]]),
               "并联定时器件归属错误")
        group = [k for refs in parallel.values() for k in _names(refs)]
        _names([rule["blank"], *delays, *group])
        scale = _num(rule["us_per_nf"],1)
        tol = _num(rule["timer_ppm"],0,PPM-1)/PPM
        def timer(ref):
            a,b = limits(ref,"nF")
            for other in parallel.get(ref, []):
                pins = set(parts[ref]["pins"].values())
                ensure(len(pins)==2 and None not in pins and
                       set(parts[other]["pins"].values())==pins, "定时电容未接在同一对端点")
                lo,hi = limits(other,"nF")
                a,b = a+lo,b+hi
            return a*scale*(1-tol), b*scale*(1+tol)
        blank = timer(rule["blank"])
        periods = [timer(k) for k in delays]
        timings[rule["id"]] = rule, periods
        result = {}
        for j,suffix in enumerate(("min_us","max_us")):
            gap = sum(p[j] for p in periods)
            result.update({"blank_"+suffix:blank[j],"last_check_"+suffix:gap+len(up)*blank[j],
                           "last_disable_"+suffix:gap,"smallest_gap_"+suffix:min(p[j] for p in periods)})
        return result,{"startup_order":0 if up==required else -1,
                       "shutdown_order":0 if down==required[::-1] else -1}
    raise ValueError("未知电气模型 " + kind)


def _net(parts, endpoint):
    ref, sep, pin = endpoint.partition(".")
    ensure(sep and pin in parts[ref]["pins"], "无效物理端点 " + endpoint)
    net = parts[ref]["pins"][pin]
    ensure(net is not None, "端点空接 " + endpoint)
    return net


def assess(spec, design, drawing=None):
    """Never infer a manufacturing or power-on release from static comparisons."""
    try:
        fields(spec, ("schema","project_id","parts","values","rules","pending"))
        fields(design, ("schema","project_id","name","parts","links","pages"))
        ensure(spec["schema"]=="copperpact.electrical.v1" and design["schema"]=="copperpact.folio.v1"
               and spec["project_id"]==design["project_id"], "设计与电气规则身份不同")
        string(spec["project_id"])
        parts, values, rules = spec["parts"],spec["values"],spec["rules"]
        _physical(parts)
        _physical(design["parts"])
        ensure(type(values) is dict and values and type(rules) is list and rules, "电气依据不能为空")
        for ref,item in values.items():
            fields(item, ("unit","nominal","initial_ppm","drift_ppm"))
            ensure(item["unit"] in ("ohm","mohm","nF") and len(parts[ref]["pins"])==2, "需要两端元件 " + ref)
            _limits(item)
        conflicts = []
        for ref in sorted(parts.keys() | design["parts"].keys()):
            actual = design["parts"].get(ref,{})
            if ref not in parts or any(actual.get(k)!=parts[ref][k] for k in ("code","pins")):
                conflicts.append("料号或端点不符 " + ref)
        stamp = None
        if drawing is not None:
            measured,stamp = _actual(drawing,design,values)
            for ref,item in values.items():
                if measured[ref]!=(item["nominal"],item["initial_ppm"]):
                    conflicts.append("原生标称值或容差不符 " + ref)
        rails,results,seen = {},[],set()
        returns,timings = {},{}
        for rule in rules:
            for field in ("id","kind","source"):
                string(rule[field])
            ensure(rule["id"] not in seen, "检查编号重复")
            seen.add(rule["id"])
            computed, margins = _evaluate(rule,values,rails,parts,returns,timings)
            failed = [k for k,v in margins.items() if v<0]
            if failed:
                conflicts.append(rule["id"]+" · "+", ".join(failed))
            def rounded(row):
                return {k:round(float(v),6) for k,v in row.items()}
            results.append(dict(id=rule["id"], kind=rule["kind"], source=rule["source"],
                                computed=rounded(computed),margins=rounded(margins),failed=failed))
        ensure(type(spec["pending"]) is list, "待核项必须为列表")
        for note in spec["pending"]:
            string(note)
        return dict(mode="offline", status="rejected" if conflicts else "review_required",
                    project_id=spec["project_id"], input_sha256=digest([spec,design]),
                    drawing_sha256=stamp, checks=results, conflicts=conflicts, pending=spec["pending"],
                    release_allowed=False)
    except (TypeError, KeyError, IndexError, AttributeError) as err:
        raise ValueError("电气约束缺少对象、端点或必要量值") from err
