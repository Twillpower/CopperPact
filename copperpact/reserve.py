"""Dual loss with a separately charged, directly switched capacitor reservoir."""
from fractions import Fraction as F

from .contract import fields, string
from .electrical import PPM, _interval, _limits, _names, _net, _num
from .sheet import ensure


def _device(pins, parts, count):
    names = _names(pins)
    refs = {pin.partition(".")[0] for pin in names}
    ensure(len(names) == count and len(refs) == 1, "端点须来自同一个器件")
    return refs.pop(), tuple(_net(parts, pin) for pin in pins)


def _resistor(ref, ends, parts, values):
    string(ref)
    ensure(ref in values and values[ref]["unit"] == "ohm" and
           set(parts[ref]["pins"].values()) == set(ends), "分压或限流路径错误 " + ref)
    return _limits(values[ref])


def _warning(item, parts, values, forbidden, nets, delay):
    fields(item, ("contact supply_pin return_pin sense_pin fault_pin bias pull_down pull_up_min_ohm "
                  "high_ppm low_ppm release_us settle_us delay_us").split())
    feed, ground, fault = nets
    device, pins = _device([item[k+"_pin"] for k in ("supply","return","sense","fault")], parts, 4)
    contact, (loop, sense) = _device(item["contact"], parts, 2)
    ensure(contact != device and forbidden.isdisjoint({device, contact}) and
           pins == (feed, ground, sense, fault) and len({*nets, loop, sense}) == 5,
           "告警必须来自独立的监控器和无源触点")
    # Extra connections to the loop invalidate the simple divider model.
    for net, expected in ((loop, 2), (sense, 3)):
        ensure(sum(list(p["pins"].values()).count(net) for p in parts.values()) == expected,
               "告警触点存在其他支路 " + net)
    _, bias = _resistor(item["bias"], (feed, loop), parts, values)
    low, high = _resistor(item["pull_down"], (sense, ground), parts, values)
    up = _num(item["pull_up_min_ohm"], 1)
    closed = PPM * low / (low + bias)
    opened = PPM * high / (high + up)
    vil, vih = _interval([item["low_ppm"], item["high_ppm"]])
    ensure(vil < vih <= PPM, "无效的许可逻辑门限")
    elapsed = sum(_num(item[k], 1) for k in ("release_us","settle_us","delay_us"))
    return dict(warning_us=elapsed, closed_ppm=closed, open_ppm=opened), dict(
        warning_us=delay-elapsed, closed_ppm=closed-vih, open_ppm=vil-opened)


def _bank(refs, nets, parts, values):
    branches = _names(refs)
    shunts = {name for name, part in parts.items()
              if len(part["pins"]) == 2 and set(part["pins"].values()) == set(nets)}
    ensure(shunts == set(branches), "预充支路未完整覆盖")
    bounds = [_resistor(name, nets, parts, values) for name in branches]
    fast, slow = (1/sum(1/r for r in corner) for corner in zip(*bounds))
    return fast, slow, min(pair[0] for pair in bounds)


def _charge_time(initial, target, final, resistance, capacity):
    """Right rectangles bound the time integral. Round each step up to µs."""
    if final <= target:
        return None
    step = (target-initial)/256
    elapsed = F(0)
    for i in range(1,257):
        us = resistance * capacity * 1000 * step / (final-initial-step*i)
        elapsed += -(-us // 1)
    return elapsed / PPM


def _precharge(spec, parts, values, source, start, capacity, leak, nets):
    fast, slow, smallest = _bank(spec["resistors"], nets, parts, values)
    supply_min, supply_max = source
    peak = supply_max / fast / 1000
    hottest = supply_max**2 / smallest / PPM
    loss = _num(spec["charge_loss_uv"])
    final = supply_min - loss - leak * slow
    watts = supply_max**2 / fast / PPM
    computed, margins = {}, {}
    split = F(0)
    first = F(0)
    if "acceleration" in spec:
        from .staged import stage
        data, checks = stage(spec["acceleration"], nets, parts, values,
                             (fast, slow), supply_max, spec)
        computed.update(data)
        margins.update(checks)
        fast = data["parallel_min_ohm"]
        peak = max(peak, data["second_peak_ma"])
        watts = max(watts, data["second_peak_uw"])
        hottest = max(hottest, data["second_resistor_uw"])
        split = min(start, data["late_uv"])
        first = _charge_time(0, split, final, slow, capacity)
        if split < start:
            slow = data["parallel_max_ohm"]
            final = supply_min - loss - leak * slow
    computed.update(charge_peak_ma=peak, resistor_peak_uw=hottest, charge_final_uv=final,
                    charge_peak_uw=watts, charge_min_ohm=fast)
    margins.update(charge_ma=_num(spec["charge_limit_ma"], 1)-peak,
                   resistor_uw=_num(spec["resistor_limit_uw"], 1)-hottest)
    deadline = _num(spec["ready_max_s"], 1)
    last = _charge_time(split, start, final, slow, capacity)
    if first is None or last is None:
        margins["ready_s"] = -deadline
    else:
        computed["ready_s"] = first + last
        margins["ready_s"] = deadline - computed["ready_s"]
    return computed, margins


def _gate(item, parts, values, switch, rail, ground, observers=()):
    fields(item, "pin top bottom leakage_na rise_max_uv fall_max_uv".split())
    owner, (tap,) = _device([item["pin"]], parts, 1)
    ensure(owner == switch and tap not in (rail, ground), "储能使能未接放电开关")
    for ref, part in parts.items():
        if tap in part["pins"].values():
            ensure(ref in (owner, item["top"], item["bottom"], *observers), "使能取样节点存在未建模支路")
    bottom, _ = _resistor(item["bottom"], (tap, ground), parts, values)
    _, top = _resistor(item["top"], (rail, tap), parts, values)
    falling, rising = _interval([item["fall_max_uv"], item["rise_max_uv"]])
    ensure(falling > 0, "储能使能电压必须为正")
    loss = top * _num(item["leakage_na"]) / 1000
    return tuple(v * (1 + top/bottom) + loss for v in (rising, falling))


def evaluate(rule, values, parts, buffer_nf, off_us):
    """Reuse the transfer rail, load and hold deadline. No credit for lost inputs."""
    spec, transfer, paths = rule["reserve"], rule["transfer"], rule["paths"]
    local = "qualification" in spec
    fields(spec, ("storage charger discharger resistors charge_limit_ma resistor_limit_uw "
                  "capacity_mf ready_uv rating_uv charge_loss_uv leak_ua ready_max_s "
                  "source_limit_ma source_limit_mw extra_ma "
                  "series_uohm esr_uohm trigger_uv recovery_us reverse_ma block_us "
                  "reverse_limit_nc gate warning light_ma light_delta_uv buffer_max_nf").split()
           + sorted({"qualification","acceleration","online"} & spec.keys()))
    ensure("online" not in spec or local, "在线检测不能替代启动带载试验")
    source = _interval(transfer["selector"]["primary_uv"])
    feed, ground, fault = (_net(parts, paths[k][0]) for k in ("feed","return","fault"))
    primary, backup = (_net(parts, transfer[k][0]) for k in ("primary","backup"))
    pack, (store, ret) = _device(spec["storage"], parts, 2)
    charger, (raw, pre, neg) = _device(spec["charger"], parts, 3)
    discharger, discharge = _device(spec["discharger"], parts, 3)
    old = {pin.partition(".")[0] for pair in [*paths.values(), transfer["primary"], transfer["backup"]]
           for pin in pair}
    devices = {pack, charger, discharger}
    ensure(len(devices) == 3 and old.isdisjoint(devices) and devices.isdisjoint(values) and
           len({primary, backup, feed, ground, fault, store, pre}) == 7 and
           raw == primary and neg == ret == ground and discharge == (store, feed, ground),
           "双源失效时需要独立的充电、储能和放电路径")
    cmin, cmax = _interval(spec["capacity_mf"])
    ensure(cmin > 0, "储能容量必须为正")
    ready = _num(spec["ready_uv"], 1)
    leak = _num(spec["leak_ua"])
    observers = ()
    target = ready
    if local:
        from .qualification import qualify
        computed, margins, observers = qualify(rule, parts, values, off_us, devices,
                                               (feed, ground, fault, store, primary, backup))
        target = _num(spec["qualification"]["test_start_uv"], 1)
        ensure(target >= ready, "带载试验起点不能低于储能下限")
    else:
        computed, margins = _warning(spec["warning"], parts, values, old | devices,
                                      (feed, ground, fault), rule["detect_max_us"])
    charged, limits = _precharge(spec, parts, values, source, target, cmax, leak, (pre, store))
    if local:
        at_ready, _ = _precharge(spec, parts, values, source, ready, cmax, leak, (pre, store))
        if "ready_s" in at_ready:
            computed["to_floor_s"] = at_ready["ready_s"]
    computed.update(charged)
    margins.update(limits)
    rise, fall = _gate(spec["gate"], parts, values, discharger, feed, ground, observers)
    load = _num(transfer["current_ma"], 1)
    light = _num(spec["light_ma"], 1)
    maximum = _num(spec["buffer_max_nf"], 1)
    full = F(0)
    for ref, part in parts.items():
        if len(part["pins"]) != 2:
            continue
        ends = set(part["pins"].values())
        ensure(ends not in ({store, feed}, {store, primary}, {store, backup}, {primary, pre}),
               "存在绕过隔离器件的未建模支路 " + ref)
        if ends == {feed, ground}:
            ensure(ref in values, "母线并联支路缺少参数 " + ref)
            if values[ref]["unit"] == "nF":
                full += _limits(values[ref])[1]
    ensure(light <= load and maximum >= full, "轻载或并联容量上界不符")
    demand = load + charged.get("stuck_ma",charged["charge_peak_ma"]) + _num(spec["extra_ma"])
    watts = demand * source[1] / PPM
    computed.update(source_ma=demand, source_mw=watts)
    margins.update(source_ma=_num(spec["source_limit_ma"], 1)-demand,
                   source_mw=_num(spec["source_limit_mw"], 1)-watts)
    passive = maximum * _num(spec["light_delta_uv"], 1) / (1000000 * light)
    reverse = _num(spec["reverse_ma"], 1)
    charge = reverse * _num(spec["block_us"], 1)  # mA × µs = nC
    recovery = _num(spec["recovery_us"], 1)
    before = source[0] - load * transfer["path_uohm"] / 1000
    # A reverse pulse can overlap the output-current step. Bound both charge
    # deficit and ESR penalty; the reservoir itself cannot help during recovery.
    start = min(before, ready - _num(spec["trigger_uv"], 1))
    gap = (load * recovery + charge) * PPM / buffer_nf
    dip = (load + reverse) * transfer["esr_uohm"] / 1000
    low = start - gap - dip - transfer["reserve_uv"]
    # µA × µs / mF / 1000 = µV. Include reverse charge in both checks.
    loss = ((load * 1000 + leak) * rule["hold_min_us"] / 1000 + charge) / cmin
    path = load * (_num(spec["series_uohm"], 1) + _num(spec["esr_uohm"], 1)) / 1000
    end = ready - loss - path - transfer["reserve_uv"]
    required = transfer["minimum_uv"] + transfer.get("min_margin_uv", 0)
    if "online" in spec:
        from .online import monitor
        results, checks = monitor(rule, parts, values, (feed,ground,fault,store,primary,backup),
                                  charged["charge_min_ohm"])
        computed.update(results)
        margins.update(checks)
        # A stuck diagnostic load is fed by the reservoir, not the bus
        # buffer. Charge it for the entire hold time and the full path.
        probe = max(results["online_peak_ua"], _num(spec["online"]["current_ua"][1]))
        headroom = probe * (spec["series_uohm"] + spec["esr_uohm"]) / PPM
        depletion = probe * rule["hold_min_us"] / (1000*cmin)
        low -= headroom
        end -= headroom + depletion
        computed.update(probe_budget_ua=probe, probe_drop_uv=headroom, probe_loss_uv=depletion)
    computed.update(passive_us=passive, reverse_nc=charge, handoff_uv=low,
                    storage_loss_uv=loss, storage_path_uv=path, storage_end_uv=end,
                    enable_required_uv=rise, sustain_required_uv=fall)
    margins.update(reverse_nc=_num(spec["reverse_limit_nc"], 1)-charge,
                   rating_uv=_num(spec["rating_uv"], 1)-source[1],
                   handoff_uv=low-required, storage_end_uv=end-required,
                   enable_uv=before-rise, sustain_uv=min(low,end)-fall)
    return computed, margins
