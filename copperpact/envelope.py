"""Static coordination of falling current trips and a shunt-referenced DAC."""

from bisect import bisect_right
from fractions import Fraction

from .contract import digest, fields, string


INPUT = "copperpact.envelope.v1"
PPM = 1_000_000


def _integer(row, key, low=1, high=10**12):
    value = row[key]
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{key} 必须为 {low}～{high} 的整数")
    return value


def _rows(spec, key, count):
    values = spec[key]
    if type(values) is not list or not 1 <= len(values) <= count:
        raise ValueError(f"{key} 需要 1～{count} 项")
    return values


def _exact(value):
    # Never round a non-integral margin to zero at the JSON boundary.
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def _record(**row):
    return {key: _exact(value) for key, value in row.items()}


def _dac(dac):
    fields(dac, ("vref_mv", "bits", "upper_ohm", "lower_ohm", "shunt_uohm"))
    levels = 1 << _integer(dac, "bits", 1, 32)
    upper = _integer(dac, "upper_ohm")
    lower = _integer(dac, "lower_ohm")
    # mV / µΩ gives kA. Convert to mA before computing the integer code.
    step = Fraction(_integer(dac, "vref_mv") * lower * 10**6,
                    levels * (upper + lower) * _integer(dac, "shunt_uohm"))
    return levels, step


def _checks(margins):
    return ([key for key, margin in margins.items() if margin < 0],
            [key for key, margin in margins.items() if margin == 0])


def _stages(rows, limits, voltage, current):
    stages = []
    for row in rows:
        fields(row, ("mv", "ma"))
        mv, ma = _integer(row, "mv"), _integer(row, "ma")
        if stages and (mv <= stages[-1]["mv"] or ma >= stages[-1]["ma"]):
            raise ValueError("保护分段要求电压严格递增、电流严格递减")
        high_v, high_i = mv * (1 + voltage), ma * (1 + current)
        high_p = high_v * high_i / 1000
        failed, at_limit = _checks(dict(max_mv=limits["max_mv"] - high_v,
                                        max_ma=limits["max_ma"] - high_i,
                                        max_mw=limits["max_mw"] - high_p))
        stages.append(dict(mv=mv, ma=ma, early_mv=mv * (1 - voltage), early_ma=ma * (1 - current),
                           late_mv=high_v, late_ma=high_i, late_mw=high_p,
                           failed=failed, at_limit=at_limit))
    return stages


def _point(row, limits, stages, transitions, hardware_ok, levels, step, set_error):
    fields(row, ("mv", "ma", "max_mv") if type(row) is dict and "max_mv" in row else ("mv", "ma"))
    mv, ma = _integer(row, "mv"), _integer(row, "ma")
    peak = _integer(row, "max_mv", mv) if "max_mv" in row else mv
    max_request = Fraction(peak * ma, 1000)
    margin = limits["max_mw"] - max_request
    request, at_limit = _checks(dict(min_mv=mv - limits["min_mv"], max_mv=limits["max_mv"] - peak,
                                     min_ma=ma - limits["min_ma"], max_ma=limits["max_ma"] - ma,
                                     max_mw=margin))
    design = [] if hardware_ok else ["hardware"]
    # A comparator already trips at equality. The highest voltage in this
    # operating point therefore gives its tightest current trip.
    index = bisect_right(transitions, peak)
    if index and transitions[index - 1] == peak:
        at_limit.append("early_mv")
    trip = stages[index] if index < len(stages) else None
    set_upper = ma * (1 + set_error)
    if trip is None:
        design.append("overvoltage")
    else:
        # Test the requested rating before flooring the DAC code. Otherwise
        # a coarse DAC can hide a conflict by reducing the requested current.
        if set_upper == trip["early_ma"]:
            at_limit.append("early_ma")
        if set_upper >= trip["early_ma"]:
            design.append("early_ma")

    code = ma // step
    ideal = worst = power = error = None
    if not 0 < code < levels:
        design.append("dac_range")
    else:
        ideal = code * step
        error = ideal - ma
        worst = ideal * (1 + set_error)
        power = peak * worst / 1000
        failed, equal = _checks(dict(worst_ma=limits["max_ma"] - worst,
                                     worst_mw=limits["max_mw"] - power))
        design.extend(failed)
        at_limit.extend(equal)
        if trip is not None and worst >= trip["early_ma"]:
            design.append("worst_trip")
            if worst == trip["early_ma"]:
                at_limit.append("worst_trip")

    status = "rejected" if request else "design_conflict" if design else "review_required"
    return _record(mv=mv, ma=ma, max_mv=peak, status=status,
                   request_mw=Fraction(mv * ma, 1000), max_request_mw=max_request, margin_mw=margin,
                   stage=index + 1 if trip else None, early_mv=trip["early_mv"] if trip else None,
                   early_ma=trip["early_ma"] if trip else None, set_upper_ma=set_upper,
                   set_margin_ma=trip["early_ma"] - set_upper if trip else None,
                   code=None if request or design else code, ideal_ma=ideal,
                   quantization_ma=error, worst_ma=worst, worst_mw=power,
                   request_failed=request, design_failed=design, failed=request + design, at_limit=at_limit)


def _alternatives(point, limits, step, evaluate):
    """Search one dimension at a time, keeping the other requirement unchanged."""
    peak, mv, ma = point["max_mv"], point["mv"], point["ma"]
    options = {}
    # Above the first nonzero DAC code, current and peak voltage can only
    # tighten these checks. Voltage trips strictly decrease in current.
    first_code = -(-step.numerator // step.denominator)
    for axis, low, high in (("ma", max(limits["min_ma"], first_code), ma),
                            ("max_mv", limits["min_mv"] + peak - mv, peak)):
        def trial(value):
            if axis == "ma":
                return evaluate(dict(mv=mv, max_mv=peak, ma=value))
            return evaluate(dict(mv=value - (peak - mv), max_mv=value, ma=ma))

        if low >= high or trial(low)["failed"]:
            continue
        # high is the original failed request. Keep the adjacent failure
        # as an independently replayable witness of the integer boundary.
        while high - low > 1:
            mid = (low + high) // 2
            if trial(mid)["failed"]:
                high = mid
            else:
                low = mid
        options[axis] = dict(candidate=trial(low), next_failed=trial(high))
    return options


def assess(spec, *, alternatives=False):
    """Evaluate explicit constraints only. A clean calculation still needs engineering review."""
    fields(spec, ("schema", "name", "limits", "dac", "errors", "stages", "points"))
    if spec["schema"] != INPUT:
        raise ValueError("不支持的保护包络输入版本")
    string(spec["name"], 120)
    limits = spec["limits"]
    fields(limits, ("min_mv", "max_mv", "min_ma", "max_ma", "max_mw"))
    for unit in ("mv", "ma"):
        _integer(limits, "max_" + unit, _integer(limits, "min_" + unit))
    _integer(limits, "max_mw")
    errors = spec["errors"]
    keys = ("voltage_ppm", "current_ppm", "set_ppm")
    fields(errors, keys)
    voltage, current, set_error = (Fraction(_integer(errors, key, 0, PPM - 1), PPM) for key in keys)
    levels, step = _dac(spec["dac"])
    stages = _stages(_rows(spec, "stages", 256), limits, voltage, current)
    hardware_ok = not any(row["failed"] for row in stages)
    transitions = [row["early_mv"] for row in stages]
    def evaluate(row):
        return _point(row, limits, stages, transitions, hardware_ok, levels, step, set_error)

    points = [evaluate(row) for row in _rows(spec, "points", 4096)]
    if alternatives:
        for point in points:
            point["alternatives"] = (_alternatives(point, limits, step, evaluate)
                                     if hardware_ok and point["status"] == "design_conflict" else {})
    states = {point["status"] for point in points}
    status = next(key for key in ("rejected", "design_conflict", "review_required") if key in states)
    return _record(schema="copperpact.envelope-report.v1", name=spec["name"], input_sha256=digest(spec),
                   status=status, release_allowed=False, step_ma=step, hardware_ok=hardware_ok,
                   hardware_max_mv=stages[-1]["late_mv"], hardware_max_ma=stages[0]["late_ma"],
                   hardware_max_mw=max(row["late_mw"] for row in stages),
                   stages=[_record(**row) for row in stages], points=points)
