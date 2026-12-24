"""In-memory edits of unlocked top artwork in project-local footprint records."""

from copy import deepcopy
from hashlib import sha256
import json
import math
import re

from .contract import canonical, decode, digest, fields, string


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _bindings(source):
    refs = {}
    for row in source["parts"]:
        ref, uid = row["ref"], row["footprint"]
        string(ref)
        string(uid)
        _require(ref not in refs, "封装位号重复")
        refs[ref] = uid
    _require(refs, "缺少封装绑定")
    return refs


def _owners(records, refs):
    """A correct unused template must not certify a different instance binding."""
    components, attributes, unique = set(), {}, set()
    for head, row in records:
        uid = head["id"]
        string(uid)
        _require(uid not in unique, "PCB 器件或属性标识重复")
        unique.add(uid)
        if head["type"] == "COMPONENT":
            components.add(uid)
        elif row["key"] in ("Designator", "Footprint"):
            owner = row["parentId"]
            values = attributes.setdefault(owner, {})
            _require(row["key"] not in values, "PCB 位号或封装属性重复")
            values[row["key"]] = row["value"]
    _require(components == attributes.keys() and len(components) == len(refs) and
             {v["Designator"]: v["Footprint"] for v in attributes.values()} == refs,
             "PCB 位号与内嵌封装绑定不符")


def _documents(raw, used, *, bindings=None):
    """Keep LF separators and all original text, including an optional final record bar."""
    _require(type(raw) is bytes and 0 < len(raw) <= 32_000_000, "原生文件类型或大小不符")
    lines = raw.decode("utf8").split("\n")
    found = {}
    current = None
    pcb, on_board = None, False
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        prefix, sep, payload = line.partition("||")
        _require(sep, "原生记录缺少分隔符")
        head = decode(prefix.removeprefix("\ufeff") if index == 0 else prefix)
        payload = payload.rstrip().removesuffix("|")
        kind = head["type"]
        body = decode(payload) if payload.strip() else None
        if kind == "DOCHEAD":
            _require(bindings is not None or body["docType"] != "PCB", "不能修改已存在 PCB 的封装实例")
            on_board = body["docType"] == "PCB" and bindings is not None
            if on_board:
                _require(pcb is None, "PCB 文档身份不唯一")
                pcb = []
            current = body["uuid"] if body["docType"] == "FOOTPRINT" else None
            if current in used:
                _require(current not in found, "项目内封装身份重复")
                found[current] = []
                ids = set()
        elif on_board and kind in ("COMPONENT", "ATTR"):
            _require(body, "PCB 器件或属性已删除")
            pcb.append((head, body))
        elif current in used:
            ident = head["id"]
            string(ident)
            _require(ident not in ids and body is not None, "项目内封装图元重复或已删除")
            ids.add(ident)
        if current in used:
            found[current].append((index, head, body))
    _require(found.keys() == used and all(len(doc) > 1 for doc in found.values()), "缺少已用封装")
    if bindings is not None:
        _require(pcb, "缺少 PCB 器件记录")
        _owners(pcb, bindings)
    return lines, found


def _ink(records):
    rows = []
    for index, head, body in records:
        kind = head["type"]
        if kind in ("DOCHEAD", "META"):
            _require(body.get("locked", False) is False, "项目内封装已锁定")
            continue
        layer = body.get("layerId")
        if kind == "LAYER":
            if layer == 3 or body.get("layerType") == "TOP_SILK" or re.fullmatch(
                    r'\[\s*"LAYER"\s*,\s*3\s*\]', head["id"]):
                _require(body.get("locked") is False and body.get("use", True) is True,
                         "顶层丝印锁定或未启用")
            continue
        if kind in ("POLY", "FILL"):
            _require(type(layer) is int, "封装图形缺少有效板层")
        if layer != 3:
            continue
        if kind == "ATTR" and body.get("keyVisible") is False and body.get("valueVisible") is False:
            continue
        _require(kind in ("POLY", "FILL") and body.get("locked") is False
                 and body.get("groupId", 0) in (0, "") and not body.get("netName")
                 and not body.get("refs") and not body.get("networkList")
                 and not body.get("isBridgingCopper"), "顶丝印含锁定、关联或未支持图元")
        rows.append((index, kind, head["id"], body))
    return rows


def _replace(line, edits):
    # Parse top-level values to locate spans. Substitution by text search could
    # also change nested properties, quoted examples, or an identical number.
    offset = line.index("||")+2
    decoder = json.JSONDecoder()
    whitespace = re.compile(r"[ \t\r]*")

    def skip(pos):
        return whitespace.match(line, pos).end()

    i = skip(offset)+1
    spans = []
    while True:
        key, end = decoder.raw_decode(line, skip(i))
        begin = skip(skip(end)+1)
        _, end = decoder.raw_decode(line, begin)
        if key in edits:
            spans.append((begin, end, canonical(edits[key])))
        i = skip(end)
        if line[i] == "}":
            break
        i += 1
    _require(len(spans) == len(edits), "缺少目标丝印字段")
    for start, end, value in reversed(spans):
        line = line[:start]+value+line[end:]
    return line


def _turn(x, y, angle):
    return ((x, y), (-y, x), (-x, -y), (y, -x))[angle//90]


def _positions(board, refs):
    parts = {p["ref"]: p for p in board["parts"]}
    _require(board["unit"] == "um" and len(parts) == len(board["parts"]) and parts.keys() == refs.keys(),
             "微米板放置与封装绑定不一致")
    poses, pads = {}, {ref: {} for ref in refs}
    for ref, part in parts.items():
        x, y = part["at"]
        a = part["rotation"]
        _require(part.get("side", "Top") == "Top" and all(type(n) is int for n in (x, y, a))
                 and a in (0, 90, 180, 270), "仅支持顶面整数微米和直角方向")
        poses[ref] = x, y, a
    for pad in board["pads"]:
        ref, pin = pad["ref"], pad["pin"]
        string(pin)
        _require(ref in poses and pin not in pads[ref], "焊盘位号未知或脚号重复")
        x, y, a = poses[ref]
        u, v = pad["at"]
        w, h = pad["size"]
        _require(all(type(n) is int for n in (u, v, w, h)) and min(w, h) > 0, "焊盘坐标或尺寸无效")
        # Board dimensions are absolute and already include the placement rotation.
        dx, dy = _turn(u-x, v-y, (-a) % 360)
        if a % 180:
            w, h = h, w
        rx, ry = (w+1)//2, (h+1)//2
        pads[ref][pin] = [dx-rx, dy-ry, dx+rx, dy+ry]
    _require(all(pads.values()), "使用的封装无焊盘")
    return poses, pads


def _global_box(bounds, pose):
    left, bottom, right, top = bounds
    _require(all(type(v) is int for v in bounds) and left < right and bottom < top, "丝印框无效")
    x, y, a = pose
    corners = [_turn(u, v, a) for u in (left, right) for v in (bottom, top)]
    xs, ys = zip(*corners)
    return [x+min(xs), y+min(ys), x+max(xs), y+max(ys)]


def _geometry(body):
    def path(value):
        if type(value) is list:
            return bool(value) and all(map(path, value))
        return value in ("L", "ARC", "CIRCLE") or (type(value) in (int, float) and math.isfinite(value))

    width = body["width"]
    _require(type(width) in (int, float) and math.isfinite(width) and width >= 0
             and isinstance(body["path"], list) and path(body["path"]), "顶丝印形状无效")
    return dict(path=body["path"], width=width)


def _prepare(raw, board, source, settings):
    from .footprint_ink import fit
    from .board_index import requests, revise, projected

    fields(settings, {"width", "gap", "mask"} | (settings.keys() & {"indexes"}))
    rules = {k: settings[k] for k in ("width", "gap", "mask")}
    indexes = requests(board, settings["indexes"]) if "indexes" in settings else {}
    _require(all(type(v) is int and 0 <= v <= 10000 for v in rules.values()) and
             settings["width"] and settings["gap"], "丝印线宽和间距须为正整数微米，阻焊外扩须非负")
    refs = _bindings(source)
    poses, pads = _positions(board, refs)
    lines, docs = _documents(raw, set(refs.values()))
    changes, boxes = [], {}
    for uid, records in docs.items():
        owners = sorted(ref for ref in refs if refs[ref] == uid)
        local = pads[owners[0]]
        _require(all(pads[ref] == local for ref in owners), "共享模板焊盘几何不一致")
        entries = _ink(records)
        requested = [indexes[ref] for ref in owners if ref in indexes]
        _require(not requested or (len(owners) == 1 and entries), "不能变更共享或缺失的首脚丝印")
        if not entries:
            continue
        original = [(kind, ident, body) for _, kind, ident, body in entries]
        candidate = revise(original, local, requested[0], rules) if requested else original
        updated, bounds = fit(deepcopy(candidate), list(local.values()), **rules)
        if requested:
            _require(digest(updated) == digest(candidate), "首脚标识外框必须原位通过净距检查")
        _require(len(updated) == len(entries), "丝印图元数量变化")
        for ref in owners:
            boxes[ref] = _global_box(bounds, poses[ref])
        for (index, kind, ident, body), (new_kind, new_id, new) in zip(entries, updated):
            _require((kind, ident) == (new_kind, new_id), "丝印图元身份变化")
            before, after = _geometry(body), _geometry(new)
            _require(digest(new) == digest(dict(body, **after)), "丝印存在未授权字段变化")
            edits = {k: v for k, v in after.items() if v != before[k]}
            if edits:
                lines[index] = _replace(lines[index], edits)
                actual = decode(lines[index].partition("||")[2].rstrip().removesuffix("|"))
                _require(digest(actual) == digest(dict(body, **edits)), "丝印替换结果不符")
                changes.append(dict(footprint=uid, refs=owners, kind=kind, id=ident,
                                    before=before, after=dict(before, **edits)))
    patched = "\n".join(lines).encode("utf8")
    plan = dict(unit="um", geometry_unit="mil", settings=dict(settings),
                before_sha256=sha256(raw).hexdigest(), after_sha256=sha256(patched).hexdigest(),
                changes=changes, boxes=boxes)
    if indexes:
        plan["indexes"] = projected(board, changes, settings["indexes"])
    return patched, plan


def prepare(raw_schematic_bytes, board, source, settings):
    """Propose byte-local top legend changes on a previously verified blank-board source."""
    try:
        return _prepare(raw_schematic_bytes, board, source, settings)
    except (KeyError, IndexError, AttributeError, TypeError, RecursionError, OverflowError) as exc:
        raise ValueError("封装、焊盘或顶丝印记录不完整") from exc


def check_embedded(patched_bytes, pcb_bytes, source):
    """Verify every used footprint including unchanged records, headers and local IDs."""
    try:
        refs = _bindings(source)
        used = set(refs.values())

        def inspect(raw, bindings=None):
            _, docs = _documents(raw, used, bindings=bindings)
            return {uid: digest([(head, body) for _, head, body in records])
                    for uid, records in docs.items()}

        _require(inspect(patched_bytes) == inspect(pcb_bytes, refs), "原生 PCB 内嵌封装与原理图不一致")
        return True
    except (KeyError, IndexError, AttributeError, TypeError, RecursionError, OverflowError) as exc:
        raise ValueError("原生内嵌封装记录不完整") from exc
