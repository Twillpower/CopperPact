"""Bounds for one isolated, resistive proof pulse on a series RC reservoir."""
from fractions import Fraction as F

from .contract import fields
from .electrical import PPM, _interval, _num
from .sheet import ensure


def evaluate(spec, min_mf, max_uohm):
    """Use a measured current envelope, including its uncertainty, over the whole pulse."""
    fields(spec, ("before_uv loaded_uv after_uv error_uv load_uohm current_ua leak_ua "
                  "duration_us recovery_us age_us max_age_us isolated valid").split())
    for limit in (min_mf, max_uohm):
        ensure(type(limit) in (int, F) and limit > 0, "容量下限和串阻上限必须为正")
    ensure(type(spec["isolated"]) is bool and type(spec["valid"]) is bool,
           "隔离与测量状态必须是布尔值")

    before, loaded, after = (_num(spec[k]) for k in ("before_uv", "loaded_uv", "after_uv"))
    error = _num(spec["error_uv"])
    leak = _num(spec["leak_ua"])
    rmin, rmax = _interval(spec["load_uohm"])
    low, high = _interval(spec["current_ua"])
    short, long = _interval(spec["duration_us"])
    ensure(rmin > 0 and short > 0, "测试负载和加载时长必须为正")
    recovery = _num(spec["recovery_us"])
    age = _num(spec["age_us"])
    deadline = _num(spec["max_age_us"], 1)

    # Each endpoint may have independent error. A background path may change
    # from sourcing to sinking at the load edge, reducing the step by 2*leak.
    drop = before - after
    rebound = after - loaded
    step = low - 2*leak
    charge = (low-leak) * short  # µA × µs = pC
    residual = charge - leak*recovery
    # Require a full integer unit of separation for strict comparisons.
    margins = dict(
        proof_isolated=0 if spec["isolated"] else -1,
        proof_valid=0 if spec["valid"] else -1,
        proof_age_us=deadline-age,
        proof_loaded_uv=loaded-error-1,
        proof_drop_uv=drop-2*error-1,
        proof_rebound_uv=rebound-2*error-1,
        proof_step_ua=step-1,
        proof_charge_pc=residual-1,
        proof_load_min_ua=(loaded+error)*PPM/rmin-low,
        proof_load_max_ua=high-(loaded-error)*PPM/rmax,
    )
    if min(margins.values()) < 0:
        return {}, margins

    # Drop through the ESR can only increase the measured loaded sag.
    # This first bound does not assume the reservoir already meets its spec.
    first = charge / (1000 * (before-loaded+2*error))  # pC / µV = µF
    recovery_drop = leak * recovery / (1000 * first)
    resistance = (rebound+2*error+recovery_drop) * PPM / step
    # Even at maximum resistance and maximum step, the initial voltage
    # must be reachable within the declared current envelope.
    margins["proof_start_uv"] = (high*rmax + (high+2*leak)*resistance) / PPM - (before-error)
    if margins["proof_start_uv"] < 0:
        return {}, margins

    offset = 2*leak*resistance / PPM
    capacity = max(first, residual / (1000 * (drop+2*error+offset)))
    computed = dict(proof_capacity_mf=capacity, proof_esr_uohm=resistance,
                    proof_after_uv=after-error)
    # A finite upper bound exists only if a positive internal voltage
    # loss remains after uncertainty in both unloaded ESR offsets.
    if drop > 2*error + offset:
        most = (high+leak) * long + leak*recovery
        computed["proof_capacity_max_mf"] = most / (1000 * (drop-2*error-offset))
    margins.update(proof_capacity_mf=capacity-min_mf, proof_esr_uohm=max_uohm-resistance)
    return computed, margins
