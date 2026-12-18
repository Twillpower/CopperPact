"""P1 的本地决策边界。任何模型或回放文件都只能提出需求，不能提供核算结果。"""

import json
import re
import unicodedata

from .power import check_power

MODES = ("continuous", "unclear", "other")
NOTES = ("must", "preferences", "questions")
FIELDS = ("voltage", "current", "max_voltage")
# 不从 124V 截取 24V，也不能把 -2A、1e2A 当作 2A。
_QUANTITY = re.compile(r"(?<![0-9A-Za-z.+\-−])([0-9]+(?:\.[0-9]+)?) *(m?[VA])(?![a-zA-Z])")
_CONTINUOUS = re.compile(r"持续|连续|长时间|稳态|恒流|continuous", re.I)


def decode(text: str) -> dict:
    """拒绝同名键覆盖，避免审阅时看到的第一项和实际采用的最后一项不同。"""
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("JSON 有重复字段")
            obj[key] = value
        return obj

    try:
        data = json.loads(text, object_pairs_hook=unique)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("无法解析需求 JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("需要 JSON 对象")
    return data


def _text(value: object, size: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= size and bool(value.strip())
            and all(c.isprintable() or c in "\n\t\r" for c in value))


def validate_turns(turns: list[str]) -> None:
    if (not isinstance(turns, list) or not 1 <= len(turns) <= 8
            or not all(_text(turn, 2000) for turn in turns)):
        raise ValueError("请提供 1～8 条非空用户输入，每条最多 2000 个字符")


def _normalize(text: str) -> str:
    # 只归一 Unicode 组合字符与单位名，不作量值推断。原话仍原样保留。
    text = unicodedata.normalize("NFC", text)
    for name, unit in (("毫伏", "mV"), ("毫安", "mA"), ("伏特", "V"),
                       ("安培", "A"), ("伏", "V"), ("安", "A")):
        text = text.replace(name, unit)
    return text


def _validate(turns: list[str], proposal: dict) -> set[str]:
    if not isinstance(proposal, dict) or set(proposal) != {"mode", *NOTES, "points"}:
        raise ValueError("提案字段不符合约定")
    if proposal["mode"] not in MODES:
        raise ValueError("未知工作模式")
    for field in NOTES:
        items = proposal[field]
        if (not isinstance(items, list) or len(items) > 16
                or not all(_text(item, 500) for item in items)):
            raise ValueError(f"{field} 需要短文本列表")
    points = proposal["points"]
    if not isinstance(points, list) or len(points) > 16:
        raise ValueError("工作点应为列表，最多 16 档")

    observed = {n + unit for turn in turns for n, unit in _QUANTITY.findall(_normalize(turn))}
    used = set()
    for point in points:
        if not isinstance(point, dict) or set(point) != set(FIELDS):
            raise ValueError("工作点字段不完整或含额外字段")
        for field in FIELDS:
            value = point[field]
            if value is None:
                continue
            if not _text(value, 32):
                raise ValueError("物理量须使用带单位的字符串或 null")
            match = _QUANTITY.fullmatch(value.strip())
            if not match or "".join(match.groups()) not in observed:
                raise ValueError(f"{field} 的数值或单位在原话中无法核对")
            used.add("".join(match.groups()))
    return observed - used


def _pair_conflict(last: str, points: list[dict]) -> bool:
    """只比对最后一轮的明确对应关系。早期档位可被用户后续完整改写。"""
    text = _normalize(last)
    quantities = list(_QUANTITY.finditer(text))
    explicit = set()
    for left, right in zip(quantities, quantities[1:]):
        if not left[2].endswith("V") or not right[2].endswith("A"):
            continue
        # 限定电压和电流之间的连接词，不跨过其他条件、否定词或句子推断。
        link = text[left.end():right.start()].replace(" ", "")
        if re.fullmatch(r"(?:时|下|/|对应|@|为|持续|连续|恒流|吸收|拉载|电流|负载)*", link):
            explicit.add(("".join(left.groups()), "".join(right.groups())))
    proposed = {(p["voltage"].replace(" ", ""), p["current"].replace(" ", "")) for p in points}
    if explicit - proposed:
        return True
    # 用户已明确重列整组时，不接受夹带旧档位。一般补充回答仍允许沿用其余档位。
    return bool(explicit and "以此为准" in last and proposed != explicit)


def assess(turns: list[str], proposal: dict) -> dict:
    """返回可回放的需求记录。未决时不计算，绝不复用模型或旧文件中的功率。"""
    validate_turns(turns)
    omitted = _validate(turns, proposal)
    questions = list(proposal["questions"])
    points = proposal["points"]
    if not questions:
        if (proposal["mode"] != "continuous" or not points
                or not any(_CONTINUOUS.search(t) for t in turns)
                or re.search(r"脉冲|瞬时|峰值|不(?:要求|是|需要)?(?:持续|连续)", turns[-1])):
            questions.append("请说明各档端电压和同时持续吸收的电流，区分铭牌、峰值和实际负载。")
        elif any(not p["voltage"] or not p["current"] for p in points):
            questions.append("请补全每档持续工作点的端电压和吸收电流，注明 V 和 A。")
        elif _pair_conflict(turns[-1], points):
            questions.append("提案与最新回答中的电压、电流配对不一致，请逐档确认持续工作点。")
        elif omitted:
            # 未说明归属的最高电压尤其不能静默丢弃。允许后续明确重列整组条件。
            last = turns[-1]
            latest = {n + u for n, u in _QUANTITY.findall(_normalize(last))}
            if (len(turns) == 1 or omitted & latest or not _CONTINUOUS.search(last)
                    or not all(v.replace(" ", "") in latest for p in points for v in p.values() if v)
                    or not re.search(r"只按|改为|仅按|以此为准", last)):
                questions.append("还有未对应的数值 " + "、".join(sorted(omitted))
                                 + "。请明确各档持续值、最高电压或完整重列并说明以此为准。")

    checks = [] if questions else [
        check_power(p["voltage"], p["current"], p["max_voltage"]) for p in points
    ]
    # 任何无效输入或越界点优先于其他档位的通过，疑问阶段不产生空集通过。
    status = "clarify" if questions else next(
        s for s in ("invalid", "rejected", "clarify", "screened")
        if any(c["status"] == s for c in checks)
    )
    return {"schema": "copperpact.requirements.v1", "profile": "LoadLab 30",
            "turns": turns, "proposal": proposal, "questions": questions,
            "checks": checks, "status": status}
