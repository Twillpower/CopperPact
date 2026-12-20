"""Turn a grounded dialogue into an engineering proposal without a user-supplied file."""

import re

from .constraints import milli
from .contract import digest, validate_request
from .datasheets import CONNECTORS, reference, select
from .intent import request, restore
from .planning import bindings, plan, INPUT

# Accept only explicitly scoped quantities. Other electrical values must still
# reach the operating-point checks. Never use an unlabeled current as capacity.
_NUMBER = r"[0-9]{1,9}(?:\.[0-9]{1,3})?\s*m?"
_VOLT = re.compile(rf"(?<![\d.+−-])({_NUMBER}V)(?![a-z0-9])", re.I)
_CAPACITY = re.compile(
    rf"(?:可用(?:电流)?|可提供(?:电流)?|可供(?:电流)?|供电能力|电流预算|供电电流)"
    rf"\s*(?:为|是|[=:：])?\s*({_NUMBER}A)(?![a-z0-9])", re.I)
_POWER = re.compile(r"供电|电源|逻辑|电平|VCC|VBUS|USB|外部", re.I)
_CONFLICT = re.compile(r"不超过|不能|不得|禁止|不要|无需|不是|至少|最多|峰值|瞬时|脉冲|[~～±<>≤≥]|\d\s*(?:m?[VA])?\s*[-–—至到]", re.I)


def normalize(data):
    """Retain the original request separately. Return a replayable planning request."""
    validate_request(data)
    readings = {"mv": set(), "available_ma": set()}
    evidence, cleaned = [], []
    named_supply = re.search(r"(USB|外部)\s*(?:端|口|电源)?\s*供电", "，".join(data["turns"]), re.I)
    for n, turn in enumerate(data["turns"], 1):
        def clause(match):
            text = match[0]
            replacements = []
            for name, pattern, unit in (("mv", _VOLT, "V"), ("available_ma", _CAPACITY, "A")):
                for item in pattern.finditer(text):
                    if name == "mv" and not _POWER.search(text):
                        if not (named_supply and _VOLT.fullmatch(text.strip())):
                            continue
                    if _CONFLICT.search(text) or re.search("负载|输出电流|吸收|功耗|耗流|采样|耐压|额定|最大电压", text):
                        raise ValueError("请单独说明供电电压、逻辑电平和本接口可用的持续电流。")
                    raw = item[1]
                    value = milli(raw[:-1] + unit, unit)
                    evidence.append(dict(source_turn=n, quote=item[0], field=name, value=value))
                    readings[name].add(value)
                    replacements.append(item.span())
            for start, end in sorted(replacements, reverse=True):
                text = text[:start] + " " + text[end:]
            return text

        text = re.sub(r"[^，,；;。！？\n]+", clause, turn)
        # Canonicalize spelling and common descriptions of the signal path only.
        text = re.sub(r"RS[\s-]*485", "RS485", text, flags=re.I)
        text = re.sub(r"(USB|UART)\s*(?:转换成|转换到|转成|接入|接到|转接到|连接到)\s*(?=UART|RS485)",
                      r"\1转", text, flags=re.I)
        text = re.sub(r"(?:由|用)?(USB|外部)\s*(?:端|口|电源)?\s*(?:提供电源|供电)", r"\1供电", text, flags=re.I)
        text = re.sub(r"终端电阻(?:在外部|外置|外接)|外接终端电阻", "外部终端电阻", text)
        text = re.sub(r"自动切换(?:收发)?方向|自动收发方向", "自动方向", text)
        cleaned.append(text if text.strip() else "已记录电源条件")
    if any(len(vals) > 1 for vals in readings.values()):
        raise ValueError("出现多个电压或可用电流。本入口只支持同电压单电源，请核对后新建对话。")
    params = {k: next(iter(v)) for k, v in readings.items() if v}
    # Never let the host overwrite the raw quotes or inject additional facts.
    base = request(cleaned, project_id=data["project_id"], name=data["name"])
    return base, params, evidence


def terminals(spec):
    connectors = []
    for side, port in (("in", spec["source"]), ("out", spec["target"])):
        if port == "usb":
            pins = ["usb.vbus", side+".dm", side+".dp", "usb.gnd"]
        elif port == "uart":
            pins = [side+".tx", side+".rx", side+".enable"]
            if side == "in":
                pins.extend(["external.vcc", "external.gnd"])
        else:
            pins = [side+".a", side+".b"]
        family = "screw" if port == "rs485" else "header"
        code = CONNECTORS[family, len(pins)][0]
        connectors.append(dict(code=code, ports=pins))
    return connectors


def clarifications(required, proposed):
    """Keep compound model questions intact. Drop only covered stock questions."""
    topics = {
        "由哪个端口或电源供电？": r"USB\s*供电.*外部供电|供电来源",
        "总线采用两线半双工还是四线全双工？": "半双工.*全双工",
        "接口两侧是否要求隔离？": "是否.*隔离|需不需要.*隔离",
        "最高通信速率是多少？": "最高.*(?:波特率|速率)",
        "收发方向如何控制？": "收发方向|方向控制",
        "终端电阻如何配置？": "终端电阻|终端匹配",
    }
    extra = [q for q in required if q not in topics or
             not any(re.search(topics[q], ask, re.I) for ask in proposed)]
    return [*extra, *proposed]


def propose_design(data, online=False):
    base, params, readings = normalize(data)
    initial = plan(dict(schema=INPUT, request=base, parameters={}))
    intent = restore(base)
    spec, gaps, missing = bindings(intent)
    if initial["status"] in ("unsupported", "rejected"):
        return initial, None, None
    model = data["proposal"]
    if not model:
        raise ValueError("自动设计需要可核对的模型提案。")
    questions = clarifications(initial["questions"], model["questions"])
    if "mv" not in params:
        questions.append("供电和逻辑电平各是多少 V？目前只支持两者相同。")
    if "available_ma" not in params:
        questions.append("电源能为本接口持续提供多少电流？请写「可用电流 … mA」。")
    if not gaps and not missing and not intent["questions"] and len(params) == 2 and not model["questions"]:
        text = "，".join(data["turns"])
        if re.search(r"Type[\s-]*C|USB[\s-]*C|USB座|插座|防雷|浪涌|保护电路|TVS|ESD保护|"
                     r"自定义针序|指定引脚|指定脚序|升压|降压|电平转换|滤波|指示灯|LED|板载终端|"
                     r"[AB]\s*[,，、/]\s*[AB]|D[+-]|\d+\s*脚|[脚针]序\s*(?:为|是|[:：])|"
                     r"指定型号|\bC\d{3,}|(?:CH|THVD|MAX|SN|FT)\d{2,}", text, re.I):
            raise ValueError("存在未覆盖的接口、保护或外围要求，请先复核。不会省略这些要求出图。")
        if spec["source"] == "usb" and re.search(r"USB\s*(?:高速|超速|3\.)", text, re.I):
            raise ValueError("当前桥接器只支持 USB 全速。")
        # Require actual cited functional evidence from the model, not just
        # a successful CLI call. The deterministic rules independently bind direction.
        cited = "".join(f["quote"] for f in model["facts"] if f["kind"] in
                         ("function", "interface", "must", "supply", "condition"))
        cited = re.sub(r"[-\s]", "", cited.lower())
        if not all(port in cited for port in (spec["source"], spec["target"])):
            raise ValueError("模型未引用完整的接口对，请明确写出上游转下游。")
        if spec["isolated"]:
            raise ValueError("缺少隔离信号与隔离电源模块。")
        params.update(logic_mv=params["mv"], resources={})
        if spec["source"] == "uart":
            params["resources"] = {pin: f"J1.{i}" for i, pin in enumerate(("tx", "rx", "enable"), 1)}
        study = select({**spec, **params}, online)
        params["allocations_ma"] = study["allocations_ma"]
        study.update(readings=readings, request_sha256=digest(data), provider=data["provider"],
                     capacity_ma=params["available_ma"], voltage_mv=params["mv"])
        profile = dict(schema="copperpact.constraints.v1", name="自动选型", parameters=params,
                       connectors=terminals(spec), reference=reference({**spec, **params}, study))
        result = plan(dict(schema=INPUT, request=base, parameters=params))
        if result["circuit"] and result["selected"] != study["selected"]:
            raise ValueError("资料检索与电路选型不一致。")
        return result, profile, study
    initial["questions"] = list(dict.fromkeys(questions))
    return initial, None, None


def summary(study):
    lines = []
    for vendor, record in study["documents"].items():
        lines.append(f"{vendor} {record['edition']} · {record['status']}")
    for row in study["candidates"]:
        if row["code"] in study["selected"].values():
            label = "选用"
        elif "rate" in row["excluded"]:
            label = "速率不符"
        elif row["excluded"]:
            label = "供电不符"
        else:
            label = "备选"
        lines.append(f"{label} {row['mpn']} · {row['package']} · 上限 {row['max_bps']:,} bps")
    for key, basis in study["basis"].items():
        lines.append(f"{study['selected'][key]} 分配 {study['allocations_ma'][key]} mA · {basis}")
    lines.append(study["assumptions"])
    lines.append("排针和端子采用提议针序，信号参考地在 J1。请核对线束及共地条件。")
    return "\n".join(lines)
