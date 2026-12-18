"""先重算 P1 与 T15，再生成有证据缺口的 LoadLab 30 草案。"""

import json
import sys

from . import __version__
from .circuit import analyze, assumptions
from .coordination import envelope, propose
from .parts import candidates, cost, topology
from .records import read_request, save
from .requirements import assess

FLAGS = {
    "dac_internal_buffer_low": "片内 DAC 缓冲低端不覆盖目标",
    "nearest_code_over_limit": "最近 DAC 码会超出电流或功率限制",
    "adc_full_scale": "采样达到或超过满量程",
    "case_temperature": "壳温超过预算",
    "early_current_trip_1pct": "+1% 设流情景可能提前过流跳闸",
    "early_current_trip_5pct": "+5% 设流情景可能提前过流跳闸",
    "early_overvoltage_trip": "可能提前过压跳闸",
}


def prepare(filename: str) -> dict:
    record, digest = read_request(filename)
    request = assess(record.get("turns"), record.get("proposal"))
    # 与 P1 的诊断回放不同，P2 不允许略过已存结论的变化。比较 JSON 类型，拒绝布尔值冒充数字。
    for key in ("profile", "status", "questions", "checks"):
        if key in record and json.dumps(record[key], sort_keys=True) != json.dumps(request[key], sort_keys=True):
            raise ValueError(f"需求文件的 {key} 与复算不一致，请回放并人工确认")
    if request["status"] != "screened":
        return request

    cases = []
    for index, check in enumerate(request["checks"], 1):
        for point in check["points"]:
            cases.append({"group": index, **analyze(point)})

    limits = assumptions()
    coordination = envelope()
    coordination["groups"] = [propose(c["points"], coordination) for c in request["checks"]]
    parts = candidates()
    review = {
        "intent": "人工核对原话、档位、接口及未量化约束，确认修改范围",
        "hot_dc_soa": "逐点核对热态直流 SOA、低压余量及重复瞬态，缺证据则改选器件或重审量程",
        "control": "验证恒流环补偿、饱和恢复、DAC 低端、ADC 建立和校准误差",
        "thermal": "复核实际风量、绝缘界面、壳温及热点，不能以平均结温放行",
        "shutdown": "验证独立保护、风扇故障、取样断线和直流断路最坏动作时间",
        "mapping": "核对器件封装、引脚复用、DMA、USB 接地和工程回读",
        "cost": "补齐功率管、散热和保护等实价，复核预算",
    }
    if not all(row["within_static_limits"] for row in limits["static_trip_bands"]):
        review["static_limits"] = "最晚保护角点越界，重新分配门限"
    for case in cases:
        for flag in case["flags"]:
            review[flag] = FLAGS[flag]

    # 此阶段没有放行逻辑。即使某档 flags 为空，未核实的工程证据依然有效。
    return {"schema": "copperpact.design.v1", "version": __version__,
            "status": "review_required", "release_allowed": False,
            "input_sha256": digest, "requirements": request, "assumptions": limits,
            "topology": topology(), "parts": parts, "cost": cost(parts),
            "cases": cases, "review": review, "coordination": coordination}


def render(result: dict) -> str:
    if result["schema"] != "copperpact.design.v1":
        lines = ["需求未通过，未生成设计。", *result["questions"]]
        lines.extend(c["message"] for c in result["checks"] if c["status"] != "screened")
        return "\n".join(lines)
    lines = ["LoadLab 30 · 电路草案待审查，禁止直接投板或上电"]
    lines.append("P2 原请求与旧保护门限对照")
    for case in result["cases"]:
        point = case["input"]
        label = "标称" if point["kind"] == "nominal" else "最高"
        alerts = "，".join(FLAGS[f] for f in case["flags"]) or "无额外点位告警"
        lines.append(f"第 {case['group']} 档{label} {point['voltage_mv']} mV / {point['current_ma']} mA"
                     f" · Q1 约 {case['mosfet_nominal_nw'] / 1e9:.4f} W · {alerts}")
    lines.append("P3 · IXTH75N10L2 与独立保护提案，需确认，未修改原请求")
    for i, group in enumerate(result["coordination"]["groups"], 1):
        if group["code"] is None:
            lines.append(f"第 {i} 档停止 · {group['reason']}")
            continue
        action = "建议降额" if group["status"] == "derate" else "保留目标"
        lines.append(f"第 {i} 档{action} {group['requested_ma']} → {group['proposed_ma']} mA"
                     f" · 码 {group['code']}，理想 {group['ideal_ua']} µA"
                     f" · +5% 最小过流余量 {group['margin_ua']} µA")
    lines.append(f"首单已知部分 {result['cost']['known_first_order_cny']} 元，完整预算未知。")
    lines.extend(f"待核 · {msg}" for key, msg in result["review"].items() if key not in FLAGS)
    return "\n".join(lines)


def run(args) -> tuple[str, str]:
    result = prepare(args.file)
    if args.save and result["schema"] == "copperpact.design.v1":
        print(save(result).as_posix(), file=sys.stderr)
    return result["status"], json.dumps(result, ensure_ascii=False) if args.json else render(result)
