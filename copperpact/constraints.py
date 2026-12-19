"""Exact electrical quantities and conservative, source-bound operating points."""

import re

_UNITS = {"伏特": "V", "安培": "A", "瓦特": "W", "伏": "V", "安": "A", "瓦": "W"}
_AMOUNT = re.compile(
    r"(?<![a-zA-Z0-9.+−-])"
    + r"([0-9]{1,9})(?:\.([0-9]{1,3}))?\s*(m|毫)?(伏特|安培|瓦特|[VAW伏安瓦])(?![a-zA-Z0-9])"
)
_PEAK = re.compile(r"(?:最高|上限|最大)(?:端)?(?:电压)?(?:改为|为|到|至)?\s*$")
_LINK = re.compile(r"(?:时|下|/|@|对应|为|持续|连续|恒流|吸收|拉载|电流|负载|输出|供电|输入|提供|[，,])*")
_UNCERTAIN = re.compile(r"脉冲|瞬时|峰值|铭牌|不(?:要求|是|需要)?(?:持续|连续)|不吸收")
_ROLE = re.compile(r"输入|输出|供电|提供|吸收|拉载|电子负载")


def milli(raw: str, unit: str) -> int:
    match = _AMOUNT.fullmatch(raw.strip())
    if not match or _unit(match) != unit or (match[3] and match[2]):
        raise ValueError(f"请使用正数和 {unit}（最多三位小数）或整数 m{unit}")
    value = int(match[1]) if match[3] else int(match[1]) * 1000 + int((match[2] or "").ljust(3, "0"))
    if value <= 0:
        raise ValueError("工作条件必须为正数")
    return value


def _unit(match):
    return _UNITS.get(match[4], match[4])


def power_check(voltage, current, limit=None):
    mv, ma = milli(voltage, "V"), milli(current, "A")
    power = mv * ma
    ceiling = milli(limit, "W") * 1000 if limit is not None else None
    return dict(mv=mv, ma=ma, power_uw=power, limit_uw=ceiling,
                margin_uw=None if ceiling is None else ceiling - power)


def _source(turn, start, end, text):
    return dict(id=f"t{turn}-{start}", source_turn=turn, start=start, end=end,
                quote=text[start:end], replaces=[])


def _role(before, link, after):
    # An input voltage cannot be paired with a current supplied at another port.
    prefix = _ROLE.findall(re.split("[，,。；]", before)[-1])
    roles = prefix[-1:] + _ROLE.findall(link)
    if not roles:
        roles = _ROLE.findall(re.split("[，,。；]", after)[0])[:1]
    if set(roles) & {"输出", "供电", "提供"}:
        return "ambiguous" if "输入" in roles else "output"
    return "input" if "输入" in roles else "sink"


def _parse(text, turn, signal_ranges=()):
    points, limits, questions = [], [], []
    matches = [m for m in _AMOUNT.finditer(text)
               if not any(left <= m.start() and m.end() <= right for left, right in signal_ranges)]
    consumed = set()
    for j, v in enumerate(matches):
        if j in consumed:
            continue
        before, after = text[:v.start()], text[v.end():]
        if _unit(v) == "W":
            context = re.split("[，,。；]", before)[-1]
            if re.search(r"预算|价格|成本", context):
                questions.append("请区分预算与功率限制。")
                continue
            device = bool(re.search(r"器件|额定|数据手册", context))
            bound = re.search(r"上限|不超过|不得超过|最多|限制|保持|保留|限功率|功率级|最大|≤", context)
            if device or bound or re.match(r"\s*(?:功率级|上限|以内)", after):
                cap = dict(**_source(turn, v.start(), v.end(), text),
                           origin="device" if device else "user", uw=milli(v[0], "W") * 1000)
                if "输出" in context or "输入" in context:
                    cap["role"] = "output" if "输出" in context else "input"
                limits.append(cap)
            else:
                questions.append(f"请确认 {v[0]} 是上限、额定值还是工作目标。")
            continue
        if _unit(v) == "A":
            questions.append(f"请确认 {v[0]} 对应的端口、电压和持续工况。")
            continue
        if _PEAK.search(before):
            questions.append(f"请将最高电压 {v[0]} 与对应工作点一起列出。")
            continue
        a = matches[j + 1] if j + 1 < len(matches) else None
        link = text[v.end():a.start()] if a else after
        # A later sampling clause and its neighbours describe other ports.
        if any(v.end() <= left < v.end()+len(link) for left, _ in signal_ranges):
            link = re.split("[，,。；;]", link)[0]
            a = None
        role = _role(before, link, after)
        if role == "ambiguous":
            questions.append("请分别给出输入与输出端口的工作点。")
            continue
        if not a or _unit(a) != "A" or not _LINK.fullmatch(re.sub(r"\s", "", link)):
            if role == "input" or re.match(r"\s*供电", after):
                points.append(dict(**_source(turn, v.start(), v.end(), text), role="input",
                                   mv=milli(v[0], "V"), ma=None, max_mv=None))
            else:
                questions.append(f"请说明 {v[0]} 的端口角色和对应工作条件。")
            continue
        consumed.add(j + 1)
        if (_UNCERTAIN.search(text) or
                (role == "sink" and not re.search("持续|连续|稳态|恒流", text))):
            questions.append(f"请确认 {v[0]} 与 {a[0]} 是否为同时持续工作点。")
            continue
        end, peak = a.end(), None
        if j + 2 < len(matches):
            m = matches[j + 2]
            if _unit(m) == "V" and _PEAK.search(text[end:m.start()]):
                gap = text[end:m.start()]
                if re.fullmatch(r"[\s，,。]*(?:最后一档|本档)?(?:最高|最大)(?:端)?(?:电压)?(?:为|到|至)?\s*", gap):
                    peak, end = milli(m[0], "V"), m.end()
                    consumed.add(j + 2)
                    if peak < milli(v[0], "V"):
                        questions.append("最高电压低于标称值，请核对工况。")
        points.append(dict(**_source(turn, v.start(), end, text), role=role,
                           mv=milli(v[0], "V"), ma=milli(a[0], "A"), max_mv=peak))
    return points, limits, questions


def evaluate(turns, *, signal_ranges=None):
    """Rebuild from original turns. Never use a proposed calculation or a saved pass flag."""
    points, limits, questions = [], [], []
    replaced = set()
    pending = []
    for n, text in enumerate(turns, 1):
        new, caps, issues = _parse(text, n, (signal_ranges or {}).get(n, ()))
        # Only an explicit, complete replacement can resolve old unpaired quantities.
        if new and not issues and "以此为准" in text and all(p["ma"] for p in new):
            pending.clear()
        pending.extend(issues)
        if not issues and re.search(r"改为|改成|以此为准|替换为", text):
            for rows, incoming in ((points, new), (limits, caps)):
                for item in incoming:
                    key = "role" if rows is points else "origin"
                    old = [r for r in rows if r["id"] not in replaced and r[key] == item[key]]
                    if item.get("origin") == "device":
                        continue
                    if rows is limits:
                        old = [c for c in old if c.get("role") == item.get("role")]
                    if rows is points and "以此为准" not in text:
                        old = [r for r in old if r["mv"] == item["mv"]]
                    if len(old) == 1 or "以此为准" in text:
                        item["replaces"] = [r["id"] for r in old]
                        replaced.update(item["replaces"])
                    elif old:
                        questions.append("请明确修改哪一个工作条件。")
        points.extend(new)
        limits.extend(caps)

    active = [c for c in limits if c["id"] not in replaced]
    questions.extend(pending)
    roles = {p["role"] for p in points if p["id"] not in replaced}
    if len(roles) > 1 and any("role" not in c for c in active):
        questions.append("请标明每项功率限制对应哪个端口。")
    checks, violations = [], []
    for point in points:
        if point["id"] in replaced or point["ma"] is None:
            continue
        caps = [cap for cap in active if cap.get("role") == point["role"]
                or ("role" not in cap and len(roles) == 1)]
        if point["role"] == "sink" and not caps:
            questions.append("请说明该对象的持续吸收功率上限及来源。")
        for mv in (point["mv"], point["max_mv"]):
            if mv is None:
                continue
            for cap in caps or [None]:
                power = mv * point["ma"]
                margin = cap["uw"] - power if cap else None
                row = dict(point_id=point["id"], role=point["role"], mv=mv, ma=point["ma"],
                           limit_id=cap["id"] if cap else None, power_uw=power, margin_uw=margin)
                checks.append(row)
                if margin is not None and margin < 0:
                    violations.append(row)
    return dict(points=points, limits=limits, checks=checks, violations=violations,
                questions=list(dict.fromkeys(questions)))
