"""本地需求输入与独立输出目录。读取、摘要和解析以同一份字节为准。"""

import hashlib
import json
from pathlib import Path
import uuid

from .requirements import decode


def read_request(filename: str) -> tuple[dict, str]:
    path = Path(filename)
    if not path.is_file():
        raise ValueError("请指定可读取的需求文件")
    with path.open("rb") as source:
        raw = source.read(512_001)
    if len(raw) > 512_000:
        raise ValueError("需求文件不能超过 512000 字节")
    record = decode(raw.decode("utf-8-sig"))
    if record.get("schema") != "copperpact.requirements.v1":
        raise ValueError("不支持的需求记录版本")
    return record, hashlib.sha256(raw).hexdigest()


def save(report: dict) -> Path:
    if report["schema"] == "copperpact.requirements.v1":
        kind, name = "wish", "requirements.json"
    elif report["schema"] == "copperpact.design.v1":
        kind, name = "design", "design.json"
    else:
        raise ValueError("未知的输出类型")
    # 模型和用户文本均不参与路径拼接。每次新建目录，用临时文件避免暴露半份结果。
    root = Path("runs")
    root.mkdir(exist_ok=True)
    # Windows 临时目录可能使用 8.3 短路径。只展开预期父目录，避免把
    # runs 自身的重定向也并入预期值，导致两边同时指向错误位置。
    expected = Path.cwd().resolve(strict=True) / "runs"
    if root.is_symlink() or root.resolve(strict=True) != expected:
        raise OSError("unexpected output root")
    folder = root / (kind + "-" + uuid.uuid4().hex)
    folder.mkdir()
    target = folder / name
    stage = folder / "pending.json"
    with stage.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    stage.rename(target)
    return target
