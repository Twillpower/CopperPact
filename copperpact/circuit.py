"""LoadLab 30 名义电路与静态边界分析。输入仅来自重新计算的 T15 点。"""

from .power import MAX_MA, MAX_MV, MAX_UW, Point

SHUNT_MOHM = 50
REFERENCE_MV = 3300
LEVELS = 4096
GAIN_I = 18
DIV_V = 12
DIV_SET = 20
# 这些都是情景输入。温度为毫摄氏度，热阻为毫开尔文/瓦。
AMBIENT_MC, CASE_TARGET_MC = 40_000, 75_000
R_JC, R_CS, R_SA = 317, 300, 800
# 静态门限假设，尚无实测。电压由低到高，电流随电压收紧。
BANDS = ((9500, 2900), (13500, 2110), (19000, 1500), (27000, 1050), (29400, 960))


def _nearest(n: int, d: int) -> int:
    """正数取最近整数，恰好半码向上。此值不用于判定模拟保护门限。"""
    return (2 * n + d) // (2 * d)


def bands(table=None) -> list[dict]:
    rows = []
    for mv, ma in BANDS if table is None else table:
        late_uv, late_ua = mv * 1020, ma * 1030
        # µV × µA = pW。用最晚角点核查三条物理上限，禁止显示取整掩盖越界。
        rows.append(dict(nominal_mv=mv, nominal_ma=ma, early_uv=mv * 980,
                         early_ua=ma * 970, late_uv=late_uv, late_ua=late_ua,
                         late_power_pw=late_uv * late_ua,
                         within_static_limits=(late_uv <= MAX_MV * 1000
                                               and late_ua <= MAX_MA * 1000
                                               and late_uv * late_ua <= MAX_UW * 1_000_000)))
    return rows


def protection(mv: int, ma: int) -> dict:
    # 等于最早切档值时可能已经切换，取下一档。没有下一档时按过压风险处理。
    row = next((b for b in bands() if mv * 1000 < b["early_uv"]), None)
    if row is None:
        return {"band_mv": None, "risk": "early_overvoltage_trip"}
    margin1 = row["early_ua"] - ma * 1010
    margin5 = row["early_ua"] - ma * 1050
    return {"band_mv": row["nominal_mv"], "to_transition_uv": row["early_uv"] - mv * 1000,
            "margin_plus1_ua": margin1, "margin_plus5_ua": margin5,
            "risk": ("early_current_trip_1pct" if margin1 <= 0 else
                     "early_current_trip_5pct" if margin5 <= 0 else None)}


def thermal(power_uw: int) -> dict:
    # 用端口全部功率作保守稳态热预算。平均温度无法证明芯片局部热点或热态 SOA。
    case = AMBIENT_MC + _nearest(power_uw * (R_CS + R_SA), 1_000_000)
    junction = AMBIENT_MC + _nearest(power_uw * (R_CS + R_SA + R_JC), 1_000_000)
    # 允许热阻上限只能向下取整，避免散热器规格被放宽。
    cap = (CASE_TARGET_MC - AMBIENT_MC) * 1_000_000 // power_uw - R_CS
    return {"case_mc": case, "average_junction_mc": junction,
            "max_sink_mk_per_w": cap, "over_case_target": R_SA > cap}


def analyze(point: Point) -> dict:
    mv, ma, uw = point["voltage_mv"], point["current_ma"], point["power_uw"]
    shunt_uv = ma * SHUNT_MOHM
    shunt_nw = ma * shunt_uv
    dac_uv = shunt_uv * DIV_SET
    ref_uv = REFERENCE_MV * 1000
    code = _nearest(dac_uv * LEVELS, ref_uv)
    # 理想回算电流为 code × ref_uv / (LEVELS × 分压比 × 分流毫欧)，单位 mA。
    num, den = code * ref_uv, LEVELS * DIV_SET * SHUNT_MOHM
    trip = protection(mv, ma)
    heat = thermal(uw)
    flags = []
    if dac_uv < 150_000:
        flags.append("dac_internal_buffer_low")
    if num > MAX_MA * den or num * mv > MAX_UW * den:
        flags.append("nearest_code_over_limit")
    if shunt_uv * GAIN_I >= ref_uv or mv >= REFERENCE_MV * DIV_V:
        flags.append("adc_full_scale")
    if heat["over_case_target"]:
        flags.append("case_temperature")
    if trip["risk"]:
        flags.append(trip["risk"])
    return {
        "input": point, "shunt_uv": shunt_uv, "shunt_nw": shunt_nw,
        "vds_before_series_losses_uv": mv * 1000 - shunt_uv,
        "mosfet_nominal_nw": uw * 1000 - shunt_nw,
        "dac_target_uv": dac_uv, "ideal_nearest_code": code,
        "ideal_nearest_current_ua": _nearest(num * 1000, den),
        "adc_i_uv": shunt_uv * GAIN_I, "adc_v_uv": _nearest(mv * 1000, DIV_V),
        "adc_i_code": _nearest(shunt_uv * GAIN_I * LEVELS, ref_uv),
        "adc_v_code": _nearest(mv * LEVELS, REFERENCE_MV * DIV_V),
        "thermal": heat, "protection": trip, "flags": flags,
    }


def assumptions() -> dict:
    return {
        "shunt_mohm": SHUNT_MOHM, "set_divisor": DIV_SET, "current_gain": GAIN_I,
        "voltage_divisor": DIV_V, "reference_mv": REFERENCE_MV, "levels": LEVELS,
        "ideal_lsb": {"dac_ua": _nearest(REFERENCE_MV * 1_000_000, LEVELS * DIV_SET * SHUNT_MOHM),
                      "adc_i_ua": _nearest(REFERENCE_MV * 1_000_000, LEVELS * GAIN_I * SHUNT_MOHM),
                      "adc_v_uv": _nearest(REFERENCE_MV * DIV_V * 1000, LEVELS)},
        "ambient_mc": AMBIENT_MC, "case_target_mc": CASE_TARGET_MC,
        "thermal_mk_per_w": {"jc": R_JC, "cs": R_CS, "sa": R_SA},
        "full_30w_stress": thermal(MAX_UW), "static_trip_bands": bands(),
        "uncertainty_pct": {"band_voltage": 2, "trip_current": 3, "set_current": [1, 5]},
    }
