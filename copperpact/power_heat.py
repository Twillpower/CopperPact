"""Screen a series switch under steady load and repeated cold starts."""

from .contract import fields, string
from .electrical import _cap_bank, _net, _num
from .sheet import ensure


def evaluate(rule, values, parts):
    """Apply one complete output bank with its own current and source limits."""
    fields(rule, ("id kind source input_pin input_net bank dc_ma ron_uohm iq_ua "
                  "ambient_mc limit_mc theta_mc_w ramp_us period_us pulse_limit_uj").split())
    bank = rule["bank"]
    ensure(bank["kind"] == "cap_bank", "热预算需要完整电容组")
    for name in (bank["id"], bank["source"], rule["input_pin"], rule["input_net"]):
        string(name)
    computed, margins = _cap_bank(bank, values, parts)
    pin, net = rule["input_pin"], rule["input_net"]
    ensure(pin.partition(".")[0] == bank["supply_pin"].partition(".")[0]
           and _net(parts, pin) == net and net not in (bank["rail"], bank["return"]),
           "开关输入与电容组的器件或网络不符")
    ensure("startup_mw" in computed, "热预算需要启动斜率、负载、电流、输入电压和功率限值")
    start = bank["startup"]
    ramp = _num(rule["ramp_us"], 1)
    period = _num(rule["period_us"], 1)
    ensure(start["source_uv"] <= ramp * start["slew_v_s"] and ramp <= period,
           "启动时间与斜率上界或重复间隔冲突")
    iq = _num(rule["iq_ua"])
    ensure(iq <= start["load_ua"], "启动同期电流未覆盖器件自耗")

    # Use exact SI quantities for the heat calculation. Charge transfer and
    # full-drop load energy are separate, even for a non-linear monotone ramp.
    volts = _num(start["source_uv"], 1) / 10**6
    amps = _num(rule["dc_ma"], 1) / 1000
    conduction = amps**2 * _num(rule["ron_uohm"], 1) / 10**6
    bias = volts * iq / 10**6
    steady = conduction + bias
    charge = computed["total_max_nf"] * volts**2 / (2 * 10**9)
    load = volts * start["load_ua"] * ramp / 10**12
    pulse = charge + load
    # Do not subtract an assumed idle interval from the steady dissipation.
    repeated = pulse * 10**6 / period
    average = steady + repeated
    theta = _num(rule["theta_mc_w"], 1)
    ambient = _num(rule["ambient_mc"], -273149)
    limit = _num(rule["limit_mc"], -273149)
    steady_mc = ambient + theta * steady
    average_mc = ambient + theta * average
    computed.update(conduction_mw=conduction * 1000, bias_mw=bias * 1000,
                    steady_mw=steady * 1000, charge_uj=charge * 10**6,
                    load_uj=load * 10**6, pulse_uj=pulse * 10**6,
                    repeated_mw=repeated * 1000, average_mw=average * 1000,
                    steady_mc=steady_mc, average_mc=average_mc)
    margins.update(steady_mc=limit - steady_mc, average_mc=limit - average_mc,
                   pulse_uj=_num(rule["pulse_limit_uj"], 1) - computed["pulse_uj"])
    return computed, margins
