"""P3 纸面协调。每档共用一个提议码，最坏角点约束与工作点复核分离。"""

from .circuit import DIV_SET, LEVELS, REFERENCE_MV, SHUNT_MOHM, bands, thermal
from .power import MAX_MA, MAX_UW, MIN_MA, Point

TRIPS = ((9500, 2900), (12800, 2200), (19000, 1500), (25000, 1120),
         (27000, 1050), (29400, 960))
# 单码理想电流 (µA) 的分子、分母。只在报告边界取整。
STEP = REFERENCE_MV * 1_000_000
DEN = LEVELS * DIV_SET * SHUNT_MOHM


def _up(n: int, d: int) -> int:
    return (n + d - 1) // d


def envelope() -> dict:
    rows = bands(TRIPS)
    valid = bool(rows)
    previous_mv, previous_ma = 0, MAX_MA + 1
    for row in rows:
        mv, ma = row["nominal_mv"], row["nominal_ma"]
        # 先在整段最晚关断点校核，即使本次需求没有用到某个电压段。
        heat = thermal(_up(row["late_power_pw"], 1_000_000)) if mv > 0 and ma > 0 else None
        row["thermal"] = heat
        row["sense_threshold_uv"] = ma * SHUNT_MOHM * 18
        row["enable_above_mv"] = previous_mv
        valid &= (previous_mv < mv and 0 < ma < previous_ma and row["within_static_limits"]
                  and heat is not None and not heat["over_case_target"] and heat["case_mc"] <= 75000)
        previous_mv, previous_ma = mv, ma
    return {"bands": rows, "valid": valid, "set_high_pct": 5,
            "soa_screen": "IXTH75N10L2 Fig.14 DC, Tc ≤75°C, 1–30 V, ≤3 A, 另限 30 W",
            "buffer": "关片内缓冲，外置 U1A，低端待实测"}


def propose(points: list[Point], limits: dict) -> dict:
    requested = points[0]["current_ma"]
    peak = max(p["voltage_mv"] for p in points)
    result = dict(requested_ma=requested, peak_mv=peak, status="blocked", code=None)
    if not limits["valid"]:
        return dict(result, reason="独立保护角点或热预算无效")
    row = next((r for r in limits["bands"] if peak * 1000 < r["early_uv"]), None)
    if row is None:
        return dict(result, reason="达到最早过压切断点，降低电流无效")
    result.update(band_mv=row["nominal_mv"], early_trip_ua=row["early_ua"],
                  transition_margin_uv=row["early_uv"] - peak * 1000,
                  requested_margin_ua=row["early_ua"] - requested * 1050)
    # 不能靠取码误差偷偷保留与保护门限冲突的额定值。
    ma = min(requested, (row["early_ua"] - 1) // 1050)
    if ma < requested:
        ma = ma // 100 * 100
    if ma < MIN_MA:
        return dict(result, reason="无可建议的设流档")
    code = ma * 1000 * DEN // STEP
    high = _up(code * STEP * 105, DEN * 100)
    checks = []
    for point in points:
        mv = point["voltage_mv"]
        # 正向吸收、忽略其他串联压降，以端电压上界查图。实际 VDS 下界仍须实测。
        power = _up(mv * high, 1000)
        heat = thermal(power)
        if not (0 < code < LEVELS and high < row["early_ua"] and high <= MAX_MA * 1000
                and 1000 <= mv <= 30000 and power <= MAX_UW
                and not heat["over_case_target"] and heat["case_mc"] <= 75000):
            return dict(result, reason="设流、功率或热态曲线筛查失败")
        checks.append(dict(voltage_mv=mv, upper_power_uw=power, case_mc=heat["case_mc"],
                           port_soa_screen=True))
    return dict(result, status="derate" if ma < requested else "candidate",
                proposed_ma=ma, code=code, ideal_ua=code * STEP // DEN,
                high_ua=high, margin_ua=row["early_ua"] - high, checks=checks)
