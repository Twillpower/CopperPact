"""用原话和回答生成需求记录，或离线复核历史提案。"""

import json
import sys

from . import __version__, codex
from .records import read_request, save
from .requirements import assess


def _render(report: dict) -> str:
    lines = ["LoadLab 30 · " + report["status"]]
    for key, title in (("must", "必须项"), ("preferences", "偏好")):
        lines.extend(f"{title} · {value}" for value in report["proposal"][key])
    lines.extend(f"请确认 · {q}" for q in report["questions"])
    for i, check in enumerate(report["checks"], 1):
        lines.append(f"工作点 {i} · {check['message']}")
    lines.append("只核验持续工作点，预算、器件和工程约束仍待验证。")
    return "\n".join(lines)


def run(args) -> tuple[str, str]:
    """回放完全不调用模型，且不信任原记录中自述的状态、来源或检查结果。"""
    if args.codex:
        turns = [args.text, *args.reply]
        proposal, source = codex.propose(turns)
    else:
        record, _ = read_request(args.replay)
        turns, proposal = record.get("turns"), record.get("proposal")
        source = {"kind": "replay"}

    report = assess(turns, proposal)
    report.update(source=source, version=__version__)
    if args.save:
        print(save(report).as_posix(), file=sys.stderr)
    return report["status"], json.dumps(report, ensure_ascii=False) if args.json else _render(report)
