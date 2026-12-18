"""P3 双分压片段。独立按 docs/fragment.md 核对重开后的原生网表。"""

import base64
import binascii
import hashlib
import json
from pathlib import Path
import sys

from .design import prepare
from .eda import EdaError, Project, require

SCRIPT = Path(__file__).with_name("fragment.js")
# 按元件端点核对。生成器则按线段和实际引脚几何绘制，不从此表生成。
EXPECTED = {
    "J1": ("C124379", None, "DAC_BUF I_SET AGND V_DIV DUT_POS"),
    "R1": ("C25810", "18kΩ", "DAC_BUF SET_MID"),
    "R2": ("C21190", "1kΩ", "SET_MID I_SET"),
    "R3": ("C21190", "1kΩ", "I_SET AGND"),
    "R4": ("C25805", "110kΩ", "DUT_POS V_DIV"),
    "R5": ("C25804", "10kΩ", "V_DIV AGND"),
}


def verify(observed: dict):
    require(isinstance(observed, dict), "未收到回读结果")
    parts = observed.get("parts")
    require(isinstance(parts, list) and len(parts) == len(EXPECTED), "器件数量异常")
    refs, uids = set(), set()
    for part in parts:
        require(isinstance(part, dict), "器件记录格式异常")
        ref = part.get("ref")
        require(ref in EXPECTED and ref not in refs, f"位号异常 {ref}")
        refs.add(ref)
        uid = part.get("uid")
        require(uid and uid not in uids and part.get("footprint"), f"{ref} 身份或封装缺失或重复")
        uids.add(uid)
        code, value, pins = EXPECTED[ref]
        require(part.get("part") == code and part.get("value") == value, f"{ref} 料号或阻值不符")
        gold = {str(n): net for n, net in enumerate(pins.split(), 1)}
        actual = part.get("pins")
        require(actual == gold, f"{ref} 预期 {gold}，实际 {actual}")
    require(observed.get("rules") == [], f"原理图规则未通过 {observed.get('rules')}")


def generate(filename):
    draft = prepare(filename)
    if draft["schema"] != "copperpact.design.v1":
        return draft
    groups = draft["coordination"]["groups"]
    for group in groups:
        if group["status"] == "blocked":
            return dict(status="rejected", release_allowed=False, reason=group["reason"])
    # 当前只实现这两条固定信号链，配置漂移必须停止，不能给出旧设计的通过结论。
    limits = draft["assumptions"]
    require((limits["set_divisor"], limits["voltage_divisor"]) == (20, 12)
            and draft["topology"]["resistors_ohm"][:4] == [
                ["DAC_BUF", "I_SET", 19000], ["I_SET", "AGND", 1000],
                ["DUT+", "V_DIV", 110000], ["V_DIV", "AGND", 10000]], "分压设计已变化")
    project = Project()
    print(project.folder, file=sys.stderr, flush=True)
    version = project.initialize()
    with project.opened():
        project.invoke(SCRIPT, action="create")
    with project.opened():
        observed = project.invoke(SCRIPT, action="read")
    verify(observed)
    try:
        image = base64.b64decode(observed.pop("preview", ""), validate=True)
    except (binascii.Error, TypeError, ValueError) as exc:
        raise EdaError("无法解码图页预览") from exc
    require(image.startswith(b"\x89PNG\r\n\x1a\n"), "预览格式异常")
    (project.folder / "preview.png").write_bytes(image)
    pages = list(project.path.parent.glob("sch/*/*.esch2"))
    require(len(pages) == 1, "落盘图页数量异常")
    report = dict(schema="copperpact.fragment.v1", status="review_required", release_allowed=False,
                  scope="仅双分压与信号排针，禁止上电", bridge=version,
                  project=str(project.path), input_sha256=draft["input_sha256"], proposals=groups,
                  page_sha256=hashlib.sha256(pages[0].read_bytes()).hexdigest(), observed=observed)
    (project.folder / "verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    return report
