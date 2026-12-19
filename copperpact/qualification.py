"""Correlate an isolated load pulse and one restart trace with a local supervisor."""
from . import proof_load, restart
from .contract import fields
from .electrical import PPM, _interval, _names, _net, _num, _limits
from .reserve import _device, _resistor
from .sheet import ensure


def _chain(pins, parts):
    """Alternating pairs are external connections, consecutive pairs share a device."""
    names = _names(pins)
    ensure(len(names) >= 4 and len(names) % 2 == 0, "报警链端点数量错误")
    seen = set()
    for i in range(0, len(names), 2):
        a, b = names[i:i+2]
        net = _net(parts, a)
        ensure(net == _net(parts, b) and net not in seen and
               a.partition(".")[0] != b.partition(".")[0], "报警链断开或短接")
        if i:
            _device([names[i-1], a], parts, 2)
        seen.add(net)
    return seen


def _warning(item, rule, parts, values, controls, nets):
    fields(item, ("status permit supply return bleed capacitance_nf residual_ua "
                  "threshold_uv delay_us rearm_us").split())
    feed, ground, fault, store, primary, backup = nets
    status, permit = item["status"], item["permit"]
    a = _chain(status, parts)
    b = _chain(permit, parts)
    shared = set(nets) - {fault}
    ensure(not (a | b) & shared and _net(parts,status[0]) != _net(parts,permit[0]) and
           status[0] == rule["transfer"]["status_pin"] and
           permit[0].partition(".")[0] == controls and status[-3:] == permit[-3:] and
           status[-2:] == rule["paths"]["fault"] and fault in a & b,
           "源状态和本地许可必须汇入同一监控路径")
    owner, (_, supply, ret) = _device([status[-2], item["supply"], item["return"]], parts, 3)
    ensure(owner != controls and (supply, ret) == (feed, ground), "监控器需保持供电")
    # Until the input reaches the specified detection level, the worst
    # discharge current is bounded below by the final resistor current.
    peak = _interval(rule["transfer"]["selector"]["primary_uv"])[1]
    target = _num(item["threshold_uv"], 1)
    ensure(target < peak, "故障检测电压未低于输入上限")
    _, resistance = _resistor(item["bleed"], (primary, ground), parts, values)
    current = target/resistance - _num(item["residual_ua"])
    capacitance = _num(item["capacitance_nf"], 1)
    sources = {pin.partition(".")[0] for pin in rule["transfer"]["primary"]}
    attached = sum(_limits(values[k])[1] for k, p in parts.items()
                   if k not in sources and len(p["pins"]) == 2 and set(p["pins"].values()) == {primary, ground}
                   and values[k]["unit"] == "nF")
    ensure(current > 0 and capacitance >= attached, "回撑电流或输入总电容不满足检测模型")
    decay = capacitance * (peak-target) / (1000*current)
    elapsed = decay + _num(item["delay_us"], 1)
    return dict(input_decay_us=decay, warning_us=elapsed), dict(warning_us=rule["detect_max_us"]-elapsed)


def _load(item, proof, values, parts, nets, rating):
    fields(item, "switch resistors shunt extra_uohm resistor_limit_uw".split())
    _, (node, sense, gate) = _device(item["switch"], parts, 3)
    _, ground, _, store, _, _ = nets
    ensure(len({*nets, node, sense, gate}) == len(nets)+3, "测试支路短接")
    names = _names(item["resistors"])
    refs = {ref for ref,p in parts.items() if len(p["pins"]) == 2 and
            set(p["pins"].values()) == {store, node}}
    ensure(refs == set(names), "测试负载覆盖不完整")
    bounds = [_resistor(ref, (store,node), parts,values) for ref in names]
    shunt = item["shunt"]
    ensure(values[shunt]["unit"] == "mohm" and
           set(parts[shunt]["pins"].values()) == {sense,ground}, "电流采样回路不符")
    for ref, part in parts.items():
        if len(part["pins"]) == 2 and {node, sense}.intersection(part["pins"].values()):
            ensure(ref in refs or ref == shunt, "未建模的测试支路 " + ref)
    extra = _interval(item["extra_uohm"])
    shunt_limits = _limits(values[shunt])
    low, high = (PPM / sum(1/r for r in corner) + shunt_limits[i]*1000 + extra[i]
                 for i,corner in enumerate(zip(*bounds)))
    declared = _interval(proof["load_uohm"])
    hottest = rating**2 / min(r[0] for r in bounds) / PPM
    return dict(test_load_min_uohm=low, test_load_max_uohm=high, test_resistor_uw=hottest), dict(
        test_load_min_uohm=low-declared[0], test_load_max_uohm=declared[1]-high,
        test_resistor_uw=_num(item["resistor_limit_uw"],1)-hottest)


def qualify(rule, parts, values, off_us, devices, nets):
    spec = rule["reserve"]
    q, w = spec["qualification"], spec["warning"]
    fields(q, "controller clamp load proof restart test_start_uv".split())
    ctrl, (feed, ground, gate) = _device(q["controller"], parts, 3)
    clamp, (tap, ret, cut) = _device(q["clamp"], parts, 3)
    ensure(len(devices | {ctrl, clamp}) == len(devices)+2 and
           (feed,ground) == nets[:2] and ground == ret and
           gate == tap == _net(parts, spec["gate"]["pin"]) and
           gate not in nets and cut not in (*nets, gate), "隔离钳位或控制器回读接错")
    proof, trace = q["proof"], q["restart"]
    computed, margins = _warning(w, rule, parts, values, ctrl, nets)
    for results, limits in (
        _load(q["load"], proof, values, parts, nets, _num(spec["rating_uv"],1)),
        proof_load.evaluate(proof, _interval(spec["capacity_mf"])[0], _num(spec["esr_uohm"],1)),
        restart.evaluate(trace, off_us, _num(rule["detect_max_us"],1)),
    ):
        computed.update(results)
        margins.update(limits)

    # One physical sample set can qualify just one restart. Include the
    # entire pulse and recovery, then require time for supervisor release.
    ages = [t for t,event in trace["events"] if event == "proof"]
    releases = [t for t,event in trace["events"] if event == "release"]
    margins.update(
        single_proof=0 if len(ages)==computed["restart_cycles"]==1 else -1,
        proof_length_us=trace["proof_us"]-proof["duration_us"][1]-proof["recovery_us"],
        proof_clock_us=proof["age_us"]-computed.get("age_us",0),
        proof_lifetime_us=proof["max_age_us"]-trace["proof_max_age_us"],
        proof_leak_ua=proof["leak_ua"]-_num(spec["leak_ua"]),
        proof_pre_uv=proof["before_uv"]-proof["error_uv"]-_num(q["test_start_uv"],1),
        proof_rating_uv=spec["rating_uv"]-proof["before_uv"]-proof["error_uv"],
        proof_post_uv=computed.get("proof_after_uv",0)-_num(spec["ready_uv"],1),
    )
    rearm_min, rearm_max = _interval(w["rearm_us"])
    margins["rearm_min_us"] = rearm_min - off_us
    margins["rearm_max_us"] = min(releases,default=0)-max(ages,default=0)-rearm_max
    if "age_us" in computed:
        # Reserve charge lost between the last sample and restart even
        # without crediting a working charger during reconnection.
        delay_loss = spec["leak_ua"] * _num(proof["age_us"]) / (1000*spec["capacity_mf"][0])
        margins["proof_post_uv"] -= delay_loss
        computed["proof_idle_loss_uv"] = delay_loss
    return computed, margins, (ctrl, clamp)
