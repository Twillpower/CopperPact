"""Join verified intent facts and explicit engineering inputs. No case loaders."""

from decimal import Decimal
import re

from . import __version__
from .contract import PLAN, canonical, digest, fields
from .intent import restore
from .modules import differences, solve
from .peripherals import UNSUPPORTED

INPUT = "copperpact.planning.v1"
DIFF = "copperpact.comparison.v1"
REQUIRED = {"mv", "logic_mv", "available_ma", "allocations_ma", "resources"}
OPTIONAL = {"quotes", "prefer", "choices"}


def rate(quote):
    match = re.fullmatch(r"(?:波特率)?(\d+(?:\.\d+)?)([kmg]?)(?:bps|baud|波特|bit/s)?", quote)
    if match and len(match[1]) <= 20:
        value = Decimal(match[1]) * {"": 1, "k": 1000, "m": 10**6, "g": 10**9}[match[2]]
        if 0 < value <= 10**12 and value == int(value):
            return int(value)


def bindings(intent):
    facts = {}
    for item in intent["facts"]:
        if not item.get("proposed"):
            text = re.sub(r"\s", "", item["quote"].lower())
            facts.setdefault(item["kind"], set()).add(text)
    gaps, questions = [], []
    if intent["operation"] != "create" or "preserve" in facts:
        gaps.append("existing_project")
    if intent["points"] or intent["limits"]:
        gaps.append("additional_power_constraints")
    if "budget" in facts:
        gaps.append("board_budget")
    ports = {p.replace("-", "") for p in facts.get("interface", ())}
    text = re.sub(r"\s", "", "，".join(intent["turns"]).lower()).replace("rs-485", "rs485")
    paths = {(a, b) for a in ports for b in ports if a != b and re.search(
        re.escape(a) + "(?:转换为|转为|转|到|->|→)" + re.escape(b), text)}
    if len(ports) != 2 or len(paths) != 1:
        return {}, ["ambiguous_or_unknown_conversion", *gaps], questions
    source, target = paths.pop()
    result = dict(source=source, target=target)
    for key, mapping in {
        "supply": {"usb供电": "usb", "外部供电": "external"},
        "direction": {"自动方向": "auto", "自动收发": "auto", "自动控制方向": "auto",
                      "硬件方向": "hardware", "硬件控制方向": "hardware"},
        "duplex": {"两线半双工": "half", "半双工": "half"},
        "termination": {"外部终端": "external", "外部终端电阻": "external",
                        "外部终端匹配": "external"},
    }.items():
        values = {mapping.get(v) for v in facts.get(key, ())}
        if not values and key in ("duplex", "termination") and target != "rs485":
            result[key] = "none"
        elif not values:
            questions.append("请确认 " + key)
        elif None in values or len(values) != 1:
            gaps.append("unsupported_" + key)
        else:
            result[key] = values.pop()
    # Supported half-duplex stages share a single control line. A low level
    # selects receive. An inverted command needs an unmodelled conversion.
    if target == "rs485" and re.search(
            r"(?:(?:发送|驱动)(?:使能)?|方向(?:控制)?|(?<![a-z])(?:de|txen|dir))"
            r"(?:引脚|信号|脚|线)?[为是:：=，,]?(?:低(?:电平)?有效|activelow)"
            r"|(?:接收使能|(?<![a-z])(?:rxen|re#?))(?:引脚|信号|脚|线)?[为是:：=，,]?(?:高(?:电平)?有效|activehigh)"
            r"|(?:低电平|拉低|=0)(?:时|为|表示|使能)?发送|(?:高电平|拉高|=1)(?:时|为|表示|使能)?接收"
            r"|发送时(?:拉低|为低电平)|接收时(?:拉高|为高电平)", text):
        gaps.append("unsupported_direction_polarity")
    rates = {rate(re.sub(r"^波特率[为是:：=]", "波特率", v)) for v in facts.get("rate", ())}
    if not rates or len(rates) != 1 or None in rates:
        questions.append("请给出唯一的最高串行速率。")
    else:
        result["rate_bps"] = rates.pop()
    isolated = {f["value"] for f in intent["facts"] if f["kind"] == "isolation"}
    if len(isolated) != 1:
        questions.append("请明确本版本的隔离要求。")
    else:
        result["isolated"] = isolated.pop()
    if any(f["kind"] == "ground" and not f["value"] for f in intent["facts"]):
        result["isolated"] = True
    if re.search(r"(?:禁止|不能|不要|不允许|不用|无需|不得)(?:使用)?(?:usb|uart|rs485|自动|硬件|外部|两线)", text):
        gaps.append("negated_requirement")
    return result, gaps, questions


def plan(data):
    fields(data, ("schema", "request", "parameters"))
    params = data["parameters"]
    if (data["schema"] != INPUT or type(data["request"]) is not dict or type(params) is not dict
            or params.keys() - REQUIRED - OPTIONAL):
        raise ValueError("需要 planning.v1、R1 记录与明确的工程参数")
    intent = restore(data["request"])
    report = dict(schema=PLAN, version=__version__, input=data, project_id=intent["project_id"], name=intent["name"],
                  intent_revision=intent["revision"], revision=digest(data), release_allowed=False,
                  facts=intent["facts"], checks=intent["checks"], conflicts=intent["conflicts"],
                  questions=list(intent["questions"]), status=intent["status"], gaps=[], circuit=None,
                  verification={k: "not_run" for k in ("simulation", "impedance", "schematic_drc",
                                                       "pcb_drc", "readback", "hardware")})
    # Do not silently plan only the supported converter from a larger request.
    report["gaps"] = [g for g in intent["gaps"] if g in UNSUPPORTED]
    if intent["status"] in ("rejected", "clarify"):
        report["gaps"].append("R1 约束冲突或待澄清，请先复核原话。")
        return report
    if report["gaps"]:
        report["status"] = "unsupported"
        return report
    # Reject conflicting named rails even when the supplied voltage uses a
    # lowercase unit and was not parsed as an operating point.
    rails = re.findall(r"(?i)(?:vcc|vdd|电源电压|供电电压)\s*[=:：为]?\s*(\d+(?:\.\d+)?)\s*(mv|v)(?![a-z])",
                       "，".join(intent["turns"]))
    if "mv" in params and any(Decimal(v) * (1 if unit.lower()=="mv" else 1000) != params["mv"]
                              for v, unit in rails):
        report.update(status="rejected", gaps=["supply_voltage_mismatch"])
        return report
    spec, gaps, questions = bindings(intent)
    if gaps:
        report.update(status="unsupported", gaps=gaps)
        return report
    missing = sorted(REQUIRED - params.keys())
    if missing:
        questions.append("请补充 " + ", ".join(missing))
    if questions:
        report.update(status="clarify", questions=questions)
        return report
    spec.update(params)
    report.update(parameters=spec, **solve(spec))
    if report["circuit"]:
        report["circuit"].update(project_id=report["project_id"], revision=report["revision"],
                                 intent_revision=intent["revision"], catalog=report["catalog"],
                                 fact_ids=[f["id"] for f in intent["facts"] if "id" in f])
    return report


def replay(record):
    if record.get("schema") != PLAN or not isinstance(record.get("input"), dict):
        raise ValueError("需要完整方案报告")
    result = plan(record["input"])
    if canonical(result) != canonical(record):
        raise ValueError("方案与复算不一致，请检查输入、规则和器件证据")
    return result


def compare(before, after):
    a, b = replay(before), replay(after)
    if a["project_id"] != b["project_id"]:
        raise ValueError("项目不一致，禁止沿用基线")
    result = dict(schema=DIFF, project_id=a["project_id"], before=a["revision"], after=b["revision"],
                  status=b["status"], gaps=b["gaps"], questions=b["questions"], release_allowed=False,
                  rail=[a.get("rail"), b.get("rail")], direction=[x.get("parameters", {}).get("direction")
                                                                for x in (a, b)])
    if not a["circuit"] or not b["circuit"]:
        result["gaps"] = [*b["gaps"], "缺少电路，未生成删除或改版指令。"]
        if not a["circuit"] and b["circuit"]:
            result["status"] = "unsupported"
        return result
    old, new = a["circuit"], b["circuit"]
    left, right = old["devices"], new["devices"]
    result.update(removed=sorted(left.keys()-right.keys()), added=sorted(right.keys()-left.keys()),
                  changed=sorted(k for k in left.keys() & right.keys() if left[k] != right[k]),
                  nets=differences(old["nets"], new["nets"]),
                  retained=sorted(k for k in old["nets"].keys() & new["nets"].keys()
                                  if sorted(old["nets"][k]) == sorted(new["nets"][k])),
                  resources=[old["resources"], new["resources"]],
                  parameters={k: [a["parameters"].get(k), b["parameters"].get(k)]
                              for k in sorted(a["parameters"].keys() | b["parameters"].keys())
                              if a["parameters"].get(k) != b["parameters"].get(k)})
    return result
