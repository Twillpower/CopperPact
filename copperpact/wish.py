"""用原话和回答生成需求记录，或离线复核历史提案。"""

import json
from pathlib import Path
import sys
import uuid

from . import __version__, codex
from .requirements import assess, decode


def _save(report: dict) -> Path:
    # 模型和用户文本均不参与路径拼接。每次新建目录，用临时文件避免暴露半份结果。
    root = Path("runs")
    root.mkdir(exist_ok=True)
    if root.resolve().parent != Path.cwd() or root.is_symlink():
        raise OSError("unexpected output root")
    folder = root / ("wish-" + uuid.uuid4().hex)
    folder.mkdir()
    target = folder / "requirements.json"
    stage = folder / "pending.json"
    with stage.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    stage.rename(target)
    return target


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
        path = Path(args.replay)
        if not path.is_file() or path.stat().st_size > 512_000:
            raise ValueError("回放需要不超过 512000 字节的需求文件")
        record = decode(path.read_text(encoding="utf-8-sig"))
        if record.get("schema") != "copperpact.requirements.v1":
            raise ValueError("不支持的需求记录版本")
        turns, proposal = record.get("turns"), record.get("proposal")
        source = {"kind": "replay"}

    report = assess(turns, proposal)
    report.update(source=source, version=__version__)
    if args.save:
        print(_save(report).as_posix(), file=sys.stderr)
    return report["status"], json.dumps(report, ensure_ascii=False) if args.json else _render(report)
