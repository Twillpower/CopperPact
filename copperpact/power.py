"""LoadLab 30 的持续工作点检查。只计算整数，不触及 EDA 或文件系统。"""

import re
from typing import TypedDict

MIN_MV, MAX_MV = 3300, 30000
MIN_MA, MAX_MA = 100, 3000
MAX_UW = 30_000_000

# 限定数字长度与语法，避免指数、特殊浮点值及超长整数进入物理量计算。
_QUANTITY = re.compile(r"([0-9]{1,9})(?:\.([0-9]{1,3}))? *(m?V|m?A)")
_FIELDS = {"voltage": ("标称端电压", "V"), "current": ("持续吸收电流", "A"),
           "max_voltage": ("最高端电压", "V")}


class Point(TypedDict):
    kind: str
    voltage_mv: int
    current_ma: int
    power_uw: int
    margin_uw: int


class Report(TypedDict):
    schema: str
    profile: str
    status: str
    issues: list[str]
    message: str
    limits: dict[str, int]
    points: list[Point]
    ceiling_ma: int | None


def _milli(raw: str, unit: str) -> int | None:
    if not isinstance(raw, str):
        return None
    match = _QUANTITY.fullmatch(raw.strip(" "))
    if not match:
        return None
    whole, fraction, suffix = match.groups()
    if suffix == unit:
        return int(whole) * 1000 + int((fraction or "").ljust(3, "0"))
    if suffix == "m" + unit and fraction is None:
        return int(whole)
    return None


def _watts(uw: int) -> str:
    # 显示保留所有有效微瓦位，避免接近阈值时丢掉很小的超额。
    whole, fraction = divmod(uw, 1_000_000)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".") + " W"


def check_power(voltage: str | None, current: str | None,
                max_voltage: str | None = None) -> Report:
    """检查一个已确认的持续请求。None 表示未知，不推断铭牌或负载模式。"""
    report: Report = {
        "schema": "copperpact.power.v1", "profile": "LoadLab 30",
        "status": "invalid", "issues": [], "message": "",
        "limits": {"min_mv": MIN_MV, "max_mv": MAX_MV, "min_ma": MIN_MA,
                   "max_ma": MAX_MA, "max_uw": MAX_UW},
        "points": [], "ceiling_ma": None,
    }
    values: dict[str, int] = {}
    issues = report["issues"]
    lines: list[str] = []
    for field, raw in (("voltage", voltage), ("current", current), ("max_voltage", max_voltage)):
        if raw is None:
            continue
        label, unit = _FIELDS[field]
        value = _milli(raw, unit)
        if value is None:
            issues.append("invalid_" + field)
            lines.append(f"请更正{label}，使用 {unit}（最多三位小数）或整数 m{unit}。")
        else:
            values[field] = value

    if "voltage" in values and values.get("max_voltage", values["voltage"]) < values["voltage"]:
        issues.append("max_below_nominal")
        lines.append("最高端电压不能低于标称端电压。")
    if issues:
        report["message"] = "\n".join(lines)
        return report

    for field in ("voltage", "current"):
        if field not in values:
            label, unit = _FIELDS[field]
            issues.append("missing_" + field)
            lines.append(f"请提供{label}（{unit} 或 m{unit}）。")
    if issues:
        report.update(status="clarify", message="\n".join(lines))
        return report

    ma = values["current"]
    if not MIN_MA <= ma <= MAX_MA:
        issues.append("current_range")
        lines.append(f"持续电流 {ma} mA 超出开启范围 {MIN_MA}～{MAX_MA} mA。")

    # 恒流下功率随电压单调增加。用户明确给出两个端点时保留两个结果。
    for field, kind, label in (("voltage", "nominal", "标称"), ("max_voltage", "maximum", "最高")):
        if field not in values:
            continue
        mv = values[field]
        if not MIN_MV <= mv <= MAX_MV:
            issues.append(kind + "_voltage_range")
            lines.append(f"{label}电压 {mv} mV 超出 {MIN_MV}～{MAX_MV} mV。")
        uw = mv * ma  # mV × mA = µW，比较前不舍入。
        margin = MAX_UW - uw
        report["points"].append(Point(kind=kind, voltage_mv=mv, current_ma=ma,
                                      power_uw=uw, margin_uw=margin))
        if margin < 0:
            issues.append(kind + "_power")
            detail = "超出 " + _watts(-margin)
        else:
            detail = "余量 " + _watts(margin)
        lines.append(f"{label}点 {mv} mV × {ma} mA 需要 {_watts(uw)}，"
                     f"上限 {_watts(MAX_UW)}，{detail}。")

    peak = values.get("max_voltage", values["voltage"])
    if MIN_MV <= values["voltage"] <= peak <= MAX_MV:
        # 整除向下取整，避免把边界电流高估 1 mA。永不改写用户输入。
        ceiling = min(MAX_MA, MAX_UW // peak)
        report["ceiling_ma"] = ceiling
        lines.append(f"按 {peak} mV 计算的纸面电流上限为 {ceiling} mA。")

    if issues:
        report["status"] = "rejected"
        lines.append("拒绝变更，保留原始要求。请重新确认工作点。")
    else:
        report["status"] = "screened"
        lines.append("仅所列工作点通过初筛。")
    lines.append("尚未验证热态安全工作区、散热和保护，不授权上电。")
    report["message"] = "\n".join(lines)
    return report
