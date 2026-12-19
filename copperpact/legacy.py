"""Explicit, read-only v1 import. Never import or call the old engine."""

from collections import Counter

from .constraints import evaluate, milli
from .contract import fields, strings, validate_turns
from .intent import analyze, request


def import_v1(record, sha256, project_id=None):
    required = {"schema", "turns", "proposal"}
    optional = {"profile", "status", "checks", "questions", "version", "source"}
    if (record.get("schema") != "copperpact.requirements.v1" or
            not required <= record.keys() <= required | optional):
        raise ValueError("旧档版本或字段无效")
    turns, proposal = record["turns"], record["proposal"]
    validate_turns(turns)
    fields(proposal, ("mode", "must", "preferences", "questions", "points"))
    for key in ("must", "preferences", "questions"):
        strings(proposal[key])
    if proposal["mode"] not in ("continuous", "unclear", "other"):
        raise ValueError("旧档工作模式无效")
    if type(proposal["points"]) is not list or len(proposal["points"]) > 16:
        raise ValueError("旧档工况格式无效")
    supplied = []
    for point in proposal["points"]:
        names = ("voltage", "current", "max_voltage")
        fields(point, names)
        if not all(v is None or isinstance(v, str) for v in point.values()):
            raise ValueError("旧档物理量格式无效")
        supplied.append(tuple(milli(point[k], "A" if k == "current" else "V")
                              if point[k] is not None else None for k in names))

    current = evaluate(turns)["points"]
    replaced = {ref for row in current for ref in row["replaces"]}
    actual = [(p["mv"], p["ma"], p["max_mv"]) for p in current if p["id"] not in replaced]
    questions = []
    if Counter(supplied) != Counter(actual):
        questions.append("旧提案与原话的工况配对不符，请用新请求确认。")
    if proposal["questions"] or proposal["mode"] != "continuous":
        questions.append("旧档含未决条件，请按原话重新确认。")
    if any(proposal[k] for k in ("must", "preferences")):
        questions.append("请核对旧提案的必须项和偏好，新记录仅以原话为准。")
    origin = dict(parser="v1", sha256=sha256, questions=questions)
    result = analyze(request(turns, project_id=project_id, origin=origin))
    if "status" in record and (record["status"] not in ("screened", "clarify", "rejected", "invalid")
                               or record["status"] == "screened" and result["status"] == "rejected"):
        raise ValueError("旧档自述状态与复算矛盾")
    return result
