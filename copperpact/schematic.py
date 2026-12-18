"""按 docs/fragment.md 和 docs/p4.md 独立核对各阶段重开后的原生网表。"""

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


FEEDBACK = {
    "U1": ("C5118858", None, "DAC_BUF DAC_BUF DAC_RAW AGND I_SET FB_NEG GATE_DRIVE AUX_12V"),
    "J2": ("C124376", None, "AUX_12V AGND DAC_RAW"),
    "C1": ("C1591", "100nF", "AUX_12V AGND"),
    "R6": ("C21190", "1kΩ", "SH_HI FB_NEG"),
    "C2": ("C1591", "100nF", "FB_NEG GATE_DRIVE"),
    "R7": ("C22775", "100Ω", "GATE_DRIVE GATE"),
    "R8": ("C17900", "100kΩ", "GATE SH_HI"),
}
POWER = {
    "J3": ("C8465", None, "INPUT_POS AGND"),
    "F1": ("C27515", None, "INPUT_POS DUT_POS"),
    "D1": ("C19229", None, "DUT_POS REV_OK"),
    "K1": ("C53562", None, "AUX_12V COIL_LOW LOAD_D REV_OK"),
    "D2": ("C2099", None, "AUX_12V COIL_LOW"),
    "J4": ("C8465", None, "COIL_LOW AGND"),
    "Q1": ("C3290688", None, "GATE LOAD_D SH_HI"),
    "R9": ("C2994645", "50mΩ", "SH_HI AGND"),
}
STAGES = {"divider": EXPECTED, "feedback": EXPECTED | FEEDBACK, "power": EXPECTED | FEEDBACK | POWER}
# 原生网表的供应商封装名称只用于识别换料，焊盘和热设计另行验收。
DEVICES = {
    "U1": ("TPA1882-SR", "SOIC-8"),
    "Q1": ("IXTH75N10L2", "TO-247"),
    "R9": ("HoLLR2512-3W-50mR-1%", "2512"),
    "F1": ("0451004.MRL", "2410"),
    "K1": ("HF32F-G/012-HS", "插件,18.4x10.2mm"),
    "D1": ("SS510C", "SMC(DO-214AB)"),
    "D2": ("1N4148W", "SOD-123"),
    "J3": ("WJ500V-5.08-2P", "插件,P=5.08mm"),
    "J4": ("WJ500V-5.08-2P", "插件,P=5.08mm"),
}
SCOPES = {"divider": "双分压片段", "feedback": "恒流反馈片段，未接功率管及分流器",
          "power": "恒流与功率输入，独立保护与锁存尚未接入"}


def verify(observed: dict, stage="divider"):
    expected = STAGES[stage]
    require(isinstance(observed, dict), "未收到回读结果")
    parts = observed.get("parts")
    require(isinstance(parts, list) and len(parts) == len(expected), "器件数量异常")
    refs, uids = set(), set()
    for part in parts:
        require(isinstance(part, dict), "器件记录格式异常")
        ref = part.get("ref")
        require(ref in expected and ref not in refs, f"位号异常 {ref}")
        refs.add(ref)
        uid = part.get("uid")
        require(uid and uid not in uids and part.get("footprint"), f"{ref} 身份或封装缺失或重复")
        uids.add(uid)
        code, value, pins = expected[ref]
        if ref in DEVICES:
            device = (part.get("mpn"), part.get("package"))
            require(device == DEVICES[ref], f"{ref} 预期型号和封装 {DEVICES[ref]}，实际 {device}")
        require(part.get("part") == code and part.get("value") == value, f"{ref} 料号或阻值不符")
        gold = {str(n): net for n, net in enumerate(pins.split(), 1)}
        actual = part.get("pins")
        require(actual == gold, f"{ref} 预期 {gold}，实际 {actual}")
    require(observed.get("rules") == [],
            f"原理图规则未通过 {observed.get('rules')} {observed.get('affected', [])}")
    nets = [net for part in parts for net in part["pins"].values()]
    return {"parts": len(parts), "pins": len(nets), "nets": len(set(nets))}


def verify_layout(observed, stage):
    """以重开后的原生矩形、文字和导线为准。线组每四个数是一段独立直线。"""
    frames, texts, wires = (observed.get(k) for k in ("frames", "texts", "wires"))
    count = {"divider": 3, "feedback": 5, "power": 6}[stage]
    require(all(isinstance(v, list) and v for v in (frames, texts, wires)), "图页版面数据缺失")
    require(len(frames) == count, "模块框数量异常")
    require(all(isinstance(f, list) and len(f) == 4 and all(type(n) in (int, float) for n in f)
                for f in frames), "模块框格式异常")
    require(all(isinstance(t, list) and len(t) == 4 and isinstance(t[2], str)
                and all(type(t[i]) in (int, float) for i in (0, 1, 3)) for t in texts),
            "图页文字格式异常")

    def inside(frame, x, y):
        left, top, width, height = frame
        return left < x < left + width and top - height < y < top

    for i, frame in enumerate(frames):
        x, y, w, h = frame
        require(20 <= x < x+w <= 1150 and 200 <= y-h < y <= 800, "模块框越界")
        for a, b, c, d in frames[:i]:
            require(x+w <= a or a+c <= x or y <= b-d or b <= y-h, "模块框重叠")
        require(any(inside(frame, tx, ty) and ty >= y-35 and label and size >= 12
                    for tx, ty, label, size in texts), "模块标题缺失")

    lengths, used = [], set()
    for group in wires:
        require(isinstance(group, list) and group and len(group) % 4 == 0
                and all(type(n) in (int, float) for n in group), "导线段格式异常")
        for i in range(0, len(group), 4):
            x, y, a, b = group[i:i+4]
            require((x == a) != (y == b), "非正交或零长线段")
            length = abs(x-a) + abs(y-b)
            require(length <= 100, f"导线段过长 {length}")
            owner = [j for j, f in enumerate(frames) if inside(f, x, y) and inside(f, a, b)]
            require(len(owner) == 1, "导线超出模块框")
            used.add(owner[0])
            lengths.append(length)
    require(len(used) == count, "空模块框")
    return {"modules": count, "segments": len(lengths), "max_segment": max(lengths),
            "total_length": sum(lengths)}


def generate(filename, stage="divider"):
    require(stage in STAGES, "未知原理图阶段")
    draft = prepare(filename)
    if draft["schema"] != "copperpact.design.v1":
        return draft
    groups = draft["coordination"]["groups"]
    for group in groups:
        if group["status"] == "blocked":
            return dict(status="rejected", release_allowed=False, reason=group["reason"])
    # 固定图页与设计参数不一致时停止，不能给出旧设计的通过结论。
    limits = draft["assumptions"]
    require((limits["set_divisor"], limits["voltage_divisor"]) == (20, 12)
            and draft["topology"]["resistors_ohm"][:4] == [
                ["DAC_BUF", "I_SET", 19000], ["I_SET", "AGND", 1000],
                ["DUT_POS", "V_DIV", 110000], ["V_DIV", "AGND", 10000]], "分压设计已变化")
    if stage != "divider":
        topology = draft["topology"]
        require(topology["pin_intent"]["U1"] == dict(zip("12345678", FEEDBACK["U1"][2].split()))
                and topology["feedback_trial"] == {"sense_ohm": 1000, "compensation_nf": 100,
                    "gate_ohm": 100, "gate_source_ohm": 100000, "bypass_nf": 100}
                and any("U1" in p["refs"] and p["lcsc"] == "C5118858" and p["mpn"] == "TPA1882-SR"
                        for p in draft["parts"]), "U1 或反馈设计已变化")
    if stage == "power":
        parts = {ref: p for p in draft["parts"] for ref in p["refs"]}
        require(limits["shunt_mohm"] == 50 and parts.get("R9", {}).get("resistance_mohm") == 50
                and all(parts.get(ref, {}).get("lcsc") == POWER[ref][0]
                        and (parts[ref]["mpn"], parts[ref]["package"]) == DEVICES[ref]
                        for ref in ("Q1", "R9"))
                and parts["Q1"]["pins"] == {"1": "G", "2": "D", "3": "S", "tab": "D"}
                and topology["power_path"] == ["J3.1", "F1", "D1", "K1.4", "K1.3", "Q1.D",
                                               "Q1.S", "R9", "J3.2"], "功率级配置已变化")
    project = Project()
    print(project.folder, file=sys.stderr, flush=True)
    version = project.initialize()
    with project.opened():
        project.invoke(SCRIPT, action="create", stage=stage)
    with project.opened():
        observed = project.invoke(SCRIPT, action="read", stage=stage)
    counts = verify(observed, stage)
    layout = verify_layout(observed, stage)
    try:
        image = base64.b64decode(observed.pop("preview", ""), validate=True)
    except (binascii.Error, TypeError, ValueError) as exc:
        raise EdaError("无法解码图页预览") from exc
    require(image.startswith(b"\x89PNG\r\n\x1a\n"), "预览格式异常")
    (project.folder / "preview.png").write_bytes(image)
    pages = list(project.path.parent.glob("sch/*/*.esch2"))
    require(len(pages) == 1, "落盘图页数量异常")
    report = dict(schema="copperpact.fragment.v1", status="review_required", release_allowed=False,
                  scope=SCOPES[stage] + "，禁止上电", bridge=version, stage=stage, counts=counts,
                  layout=layout, project=str(project.path), input_sha256=draft["input_sha256"], proposals=groups,
                  page_sha256=hashlib.sha256(pages[0].read_bytes()).hexdigest(), observed=observed)
    (project.folder / "verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    return report
