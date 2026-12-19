"""Stateless analysis. Only source turns can establish numerical constraints."""

import re
import uuid

from .constraints import evaluate
from .contract import INTENT, REQUEST, canonical, digest, validate_request
from .interfaces import inspect
from .peripherals import inspect_peripherals


def request(turns, *, name="未命名", project_id=None, proposal=None, origin=None, provider=None):
    data = dict(schema=REQUEST, turns=turns, name=name, proposal=proposal, origin=origin, provider=provider,
                project_id=uuid.uuid4().hex if project_id is None else project_id)
    validate_request(data)
    return data


def analyze(data):
    validate_request(data)
    turns = data["turns"]
    facts, conflicts, questions = inspect(turns)
    extra, pending, missing, ranges = inspect_peripherals(turns)
    facts.extend(extra)
    questions.extend(pending)
    electrical = evaluate(turns, signal_ranges=ranges)
    questions.extend(electrical.pop("questions"))
    operation = "revise" if any(re.search("改版|现有工程|原工程|修改|保留.*位置|锁定", t)
                                 for t in turns) else "create"
    if operation == "revise" and not any(f["kind"] == "preserve" for f in facts):
        questions.append("哪些已有对象必须保留，允许修改哪些范围？")
    if data["origin"]:
        questions.extend(data["origin"]["questions"])
    if data["proposal"]:
        questions.extend(data["proposal"]["questions"])
        for fact in data["proposal"]["facts"]:
            if not any(fact["quote"] == f["quote"] and fact["source_turn"] == f["source_turn"]
                       and fact["kind"] == f["kind"] for f in facts):
                facts.append({**fact, "proposed": True})
    if electrical["violations"] or conflicts:
        status = "rejected"
    elif questions:
        status = "clarify"
    elif electrical["checks"]:
        status = "screened"
    else:
        status = "unsupported"
    # A screened numerical check confers no authority to plan, draw, or release.
    result = dict(data, schema=INTENT, revision=digest(data), operation=operation,
                  status=status, facts=facts, conflicts=conflicts,
                  questions=list(dict.fromkeys(questions)), **electrical,
                  gaps=["本阶段仅分析需求，未执行选型、绘图或工程变更。", *missing],
                  release_allowed=False)
    if any(p["role"] == "input" and p["ma"] is None for p in result["points"]):
        result["gaps"].append("输入电流未知，需补充效率或实测条件。")
    return result


def restore(record):
    if record.get("schema") == REQUEST:
        return analyze({"proposal": None, "origin": None, "provider": None, **record})
    if record.get("schema") != INTENT:
        raise ValueError("未知版本或旧版记录，请明确选择旧版导入")
    data = {key: record.get(key) for key in ("project_id", "name", "turns", "proposal", "origin", "provider")}
    result = analyze(dict(data, schema=REQUEST))
    if canonical(result) != canonical(record):
        raise ValueError("记录与原话复算不一致，请检查版本、摘要和提案")
    return result


def reply(record, text, project_id, revision):
    previous = restore(record)
    if (project_id, revision) != (previous["project_id"], previous["revision"]):
        raise ValueError("项目或需求版本已变化，不能沿用旧回答")
    return analyze(request([*previous["turns"], text], name=previous["name"],
                           project_id=project_id, origin=previous["origin"]))
