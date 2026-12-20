"""Bind a literal user-requested relative translation to a verified native sheet."""
from copy import deepcopy
import re

from .contract import digest
from .revision import revise, snapshot
from .sheet import ensure


def baseline(folder):
    from .gates import terminals
    from .power_research import connectors
    from .records import read_request
    from .workspace import run_folder
    root = run_folder(folder)
    job, obs, _, sha = snapshot(root)
    path = root / "selection.json"
    ensure(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1, "缺少本地选型记录")
    data = read_request(path)[0]
    study, ref = data["study"], data["reference"]
    ports = connectors() if "calculation" in study else terminals()
    if study["spec"].get("dual"):
        from .dual_research import ports as dual_ports
        ports = dual_ports(study["spec"])
    if study["spec"].get("modular"):
        from .module_research import ports as module_ports
        ports = module_ports(study["spec"])
    ensure(data["schema"] == "copperpact.selection.v1" and data["release_allowed"] is False and
           data["project_id"] == job["project_id"] and data["drawing_sha256"] == digest(job)
           and "manual" in study and data["connectors"] == ports, "需要对应的图纸和选型记录")
    expected = dict(schema="copperpact.expected.v1", project_id=job["project_id"], **ref)
    ensure(digest(expected) == job["expected"] and ref["source"].endswith(" · " + digest(study)),
           "选型记录与独立预期不匹配")
    report = read_request(root / "report.json")[0]
    ensure(report["project_sha256"] == sha and report["input_sha256"] == digest(job)
           and report["observation_identity"] == "matched", "重开证据不符")
    return job, obs, dict(report, folder=root.as_posix()), study, ref["source"]


def segments(lines):
    # Native wires are unordered, independent x1 y1 x2 y2 records. Connecting
    # adjacent records as a polyline would introduce phantom diagonal wires.
    routes = []
    for key, line in lines.items():
        ensure(line and len(line) % 4 == 0, "导线分段不完整")
        for i in range(0, len(line), 4):
            x, y, u, v = line[i:i+4]
            ensure((x == u) != (y == v), "原生线段无效")
            routes.append(dict(id=key, line=[x,y,u,v]))
    return routes


def movement(text):
    # Do not accept a partial match, a second instruction, or a model-generated coordinate.
    match = re.fullmatch(
        r"(?:请)?(?:帮我)?(?:把|将)?(?:这张图的|图中的)?(?:输出端子|输入端子|芯片|器件|电容)?"
        r"([A-Z]{1,8}[1-9][0-9]{0,5})(?:向|往)(左|右|上|下)(?:移动|平移|挪动|挪|移)?"
        r"([1-9][0-9]{0,3})(mil|密耳)(?:[，,。；]?(?:其他|其余)(?:器件位置和电气连接|器件|位置|连线)?"
        r"(?:保持)?不变)?[。！.!]?", re.sub(r"\s+", "", text), re.I)
    ensure(match, "请指定位号、方向和距离，例如「把 J1 向右移动 100 mil」。一次只移动一个器件。")
    ref, direction, distance = match[1].upper(), match[2], int(match[3])
    ensure(distance % 50 == 0, "请使用 50 mil 的整倍数，以对齐原理图网格。")
    dx, dy = {"左":(-1,0), "右":(1,0), "上":(0,1), "下":(0,-1)}[direction]
    return ref, dx * (distance // 10), dy * (distance // 10)


def project_change(saved, text):
    ref, dx, dy = movement(text)
    root = saved["folder"]
    job, obs, _, sha = snapshot(root)
    ensure(sha == saved["sha256"] and digest(job) == saved["job_sha256"], "基线已有变更，请先复核工程。")
    keys = [k for k,v in job["parts"].items() if v["ref"] == ref]
    ensure(len(keys) == 1, "图页中没有唯一的位号 " + ref)
    key = keys[0]
    x, y = job["parts"][key]["at"]
    target = [x+dx, y+dy]
    change = dict(schema="copperpact.moves.v1", project_id=job["project_id"], attempt=1,
                  allow=[key], locked=sorted(set(job["parts"])-{key}), moves={key:target},
                  follow_labels=True)
    proposal = revise(root, root, change)
    ensure(proposal["current"] == sha == proposal["base"] and len(proposal["moves"]) == 1,
           "移动范围或原工程身份发生变化")
    # Project exactly the editor's current wire IDs and proposed point lists.
    preview = deepcopy(saved["preview"])
    lines = {r["id"]:r["line"] for r in obs["wires"]}
    for wire in proposal["moves"][0]["wires"]:
        ensure(lines[wire["id"]] == wire["old"], "关联导线基线不符")
        lines[wire["id"]] = wire["line"]
    preview["routes"] = segments(lines)
    part = next(p for p in preview["parts"] if p["ref"] == ref)
    ensure(part["at"] == [x,y], "预览与工程位置不符")
    part["at"] = target
    part["box"] = [pos + delta for pos,delta in zip(part["box"], (dx,dy,dx,dy))]
    part["contacts"] = [[u+dx,v+dy,side] for u,v,side in part["contacts"]]
    note = (f"{ref} 从 ({x}, {y}) 移到 ({target[0]}, {target[1]})，坐标单位 10 mil。"
            f"联动 {len(proposal['moves'][0]['wires'])} 条导线。保留其他器件和网络，仅修改副本。")
    return change, preview, proposal["approval"], note
