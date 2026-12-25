"""Authorized LCEDA PCB write to a new copy and verification after reopening."""

from base64 import b64decode
from collections import Counter, defaultdict
from hashlib import sha256
from importlib.resources import as_file, files
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
from zipfile import BadZipFile, ZipFile

from .contract import decode, digest
from .board_marks import plan_marks, strokes, verify_objects
from .drawing import store
from .library import EdaError, Project, require
from .pcb_check import compare_pads
from .revision import snapshot as sheet_snapshot
from .workspace import clone, files_of, fingerprint, restore, run_folder


_GROUPS = {"Clearance Error", "Clearance Error in the same footprint", "Physical Error",
           "Differential Pair Error", "Connection Error", "Netlist Error",
           "Panel Interference", "Creepage Error"}


def _invoke(project, key, op, **payload):
    foreground = op == "focus" or "live" in payload
    if op == "focus":
        project.start_drawing_channel()
    project.guard()
    args = json.dumps(dict(key, op=op, **payload), separators=(",", ":"), allow_nan=False)
    require(len(args) + args.count('"') < 27000, "PCB 操作超过 CLI 单次容量")
    if foreground and project._stdio is not None:
        result = project._stdio.board(project.sid, args)
    else:
        with as_file(files("copperpact").joinpath("board_native.js")) as script:
            result = project.call("invoke", "--session", project.sid, "--timeout", "120000",
                                  "--code-file", script.resolve().as_posix(), "--args", args)
    require(type(result) is dict and not result.get("failure"),
            "PCB " + op + " · " + str(result.get("failure") if type(result) is dict else "缺少回执"))
    return result


def _records(raw):
    active = None
    for line in raw.decode("utf-8-sig").split("\n"):
        if not line.strip():
            continue
        head, sep, data = line.strip().partition("||")
        require(sep, "原生工程记录不完整")
        h = decode(head)
        kind = h["type"]
        data = data.removesuffix("|")
        if kind == "DOCHEAD":
            doc = decode(data)
            active = (doc["docType"], doc["uuid"])
            yield active, kind, None, doc
        elif active and active[0] in ("PCB", "FOOTPRINT"):
            yield active, kind, h["id"], decode(data) if data else None


def _document(contents, suffix):
    found = [data for name, data in contents.items() if name.endswith(suffix)]
    require(len(found) == 1, "需要唯一的原生文件 " + suffix)
    return found[0]


def _rotation(part):
    value = part.get("rotation")
    require(part.get("side", "Top") == "Top" and type(value) is int and value in (0, 90, 180, 270),
            "原生 PCB 仅支持顶面直角方向 " + part["ref"])
    return value


def _matches_angle(angle, expected):
    # A host may represent 270 degrees as -90. Do not round a near-right angle.
    return type(angle) in (int, float) and -360 < angle < 360 and angle % 360 == expected


def _source(folder, expected, board, *, restoring=False, pth=None):
    """Bind to a verified, unopened PCB and the same schematic pin ledger."""
    require(not any(p.get("shape") == "polygon" for p in board["pads"]),
            "多边形焊盘仅支持离线评审，原生光绘宏与开窗尚未核验")
    job, obs, _, sha = sheet_snapshot(folder)
    require(sha == expected, "原理图源工程已变更")
    snapshot = files_of(folder)
    profile = decode(snapshot["Circuit.eprj3"].decode("utf-8-sig"))["profile"]
    require(all(len(profile[k]) == 1 for k in ("boards", "schematics", "sheets", "pcbs")),
            "仅支持单板单页")
    page = next(iter(profile["sheets"]))
    pcb, entry = next(iter(profile["pcbs"].items()))
    records = list(_records(_document(snapshot, ".epcb2")))
    require([k for _, k, _, _ in records] == ["DOCHEAD", "META"] and
            all(d == ("PCB", pcb) for d, *_ in records) and
            records[1][3]["board"] == entry["board"] == next(iter(profile["boards"])),
            "仅允许从空白且身份相符的 PCB 开始")

    require(obs.get("reopened") is True and obs["page"] == page and obs["input_sha256"] == digest(job) and
            obs["project_id"] == job["project_id"], "原理图与工程身份不一致")
    source = dict(source_sha256=expected, parts=[])
    components = []
    geometry = {}
    parts = {p["ref"]: p for p in board["parts"]}
    require(len(parts) == len(board["parts"]) == len(obs["parts"]) and board["unit"] == "um",
            "PCB 器件数或单位错误")
    for row in obs["parts"]:
        ref = row["ref"]
        p = parts.get(ref)
        require(p and p["footprint"] == row["footprint"], "封装变化 " + ref)
        _rotation(p)
        for pad in row["geometry"]:
            require(len(pad) == 10 and (ref, pad[0]) not in geometry, "重开焊盘表不完整或重复")
            geometry[ref, pad[0]] = pad
        source["parts"].append(dict(ref=ref, code=row["code"], uid=row["uid"],
                                    footprint=row["local_footprint"],
                                    pins=[[str(i), n] for i, n in enumerate(row["pins"], 1)]))
        pairs = [[q["pin"], q["net"]] for q in board["pads"] if q["ref"] == ref]
        components.append(dict(ref=ref, code=p["code"], uid=p["uid"],
                               footprint=row["local_footprint"], pads=pairs, pins=pairs))
    planned = dict(source_sha256=expected, components=components)
    require(compare_pads(source, planned)["consistent"] and
            len(board["pads"]) == sum(len(c["pads"]) for c in components), "PCB 与原理图端点不一致")
    revision = None
    if pth is not None:
        from .board_pth import derive, original
        name, = [k for k in snapshot if k.endswith(".esch2")]
        raw = snapshot[name]
        revised, rows, revision = derive(raw, obs["parts"], pth, expected, board["rules"])
        _pads(raw, original(board, revision), source, geometry=geometry)
        snapshot = {**snapshot, name: revised}
        geometry = {(row["ref"], pad[0]): pad for row in rows for pad in row["geometry"]}
    _pads(_document(snapshot, ".esch2"), board, source, geometry=geometry)
    if not restoring:
        _placement(board, parts)
    return dict(page=page, pcb=pcb), source, snapshot, geometry, revision


def _pads(raw, board, source, items=None, *, geometry=None):
    """Compare actual saved geometry to the board, not the coarser SDK pad positions."""
    shapes = defaultdict(dict)
    for (doc, uuid), kind, pid, body in _records(raw):
        if doc == "FOOTPRINT" and kind == "PAD":
            require(body and body["num"] not in shapes[uuid], "焊盘重复或已删除")
            shapes[uuid][body["num"]] = (pid, body)
    parts = {p["ref"]: p for p in board["parts"]}
    planned = {(q["ref"], q["pin"]): q for q in board["pads"]}
    require(len(planned) == len(board["pads"]) and
            (geometry is None or geometry.keys() == planned.keys()), "焊盘表身份变化")
    for p in source["parts"]:
        ref, footprint = p["ref"], p["footprint"]
        rotation = _rotation(parts[ref])
        x, y = parts[ref]["at"]
        pads = shapes[footprint]
        require(set(pads) == {k for k, _ in p["pins"]}, "项目内封装脚号不符 " + ref)
        if items is not None:
            require({n: uid for n, _, uid in items[ref]["pads"]} ==
                    {n: row[0] for n, row in pads.items()}, "焊盘身份不符 " + ref)
        for pin, (_, g) in pads.items():
            q = planned[ref, pin]
            pad = g["defaultPad"]
            hole = g["hole"]
            angle = g["padAngle"]
            w, h = pad["width"], pad["height"]
            # Rotate the local centre around the footprint origin, not the pad itself.
            u, v = _um(g["centerX"]), _um(g["centerY"])
            dx, dy = ((u, v), (-v, u), (-u, -v), (v, -u))[rotation // 90]
            at = [x+dx, y+dy]
            size = [_um(w), _um(h)]
            require(type(angle) in (int, float) and angle % 90 == 0 and min(size) > 0,
                    "焊盘角度或尺寸无效 " + ref + "." + pin)
            if (angle + rotation) % 180:
                size.reverse()
            drill = 0
            if hole is not None:
                require(hole.get("holeType") == "ROUND" and
                        type(hole.get("width")) in (int, float) and
                        type(hole.get("height")) in (int, float) and hole["width"] == hole["height"],
                        "不支持槽孔或非圆孔 " + ref + "." + pin)
                drill = _um(hole["width"])
                # Zero on both axes is a documented SMD placeholder. A tiny
                # drilled hole that rounds to zero must never use this branch.
                require(drill > 0 or (hole["width"] == 0 and geometry is not None),
                        "孔径无效或缺少重开层表 " + ref + "." + pin)
            if geometry is not None:
                layers = [1, 2, *range(15, 47)] if drill else [1]
                observed = geometry[ref, pin]
                require(observed == [pin, pad["padType"], "NORMAL", True, g["centerX"],
                        g["centerY"], angle, w, h, layers] and observed[3] is True
                        and all(type(v) is int for v in observed[-1]),
                        "封装与重开焊盘不一致 " + ref + "." + pin)
            shape = q.get("shape", "circle" if drill else "rect")
            require(_um(g["padOffsetX"]) == _um(g["padOffsetY"]) == 0 and
                    not g["specialPad"] and g["padType"] == "NORMAL" and g["plated"] is True and
                    type(g["layerId"]) is int and g["layerId"] == (12 if drill else 1)
                    and not pad.get("radius") and
                    (shape == "rect" and pad["padType"] == "RECT"
                     or shape == "circle" and pad["padType"] == "ELLIPSE" and w == h
                     or shape == "oval" and pad["padType"] == "OVAL" and size[0] != size[1])
                    and (at, size, drill) == (q["at"], q["size"], q["drill"]),
                    "封装几何不符 " + ref + "." + pin)


def _components(source, observed, board=None):
    items = {c["ref"]: c for c in observed["items"]}
    require(len(items) == len(observed["items"]) == len(observed["pins"]) ==
            len({c["id"] for c in items.values()}) == len(source["parts"]), "器件遗漏或重复")
    positions = {p["ref"]: (p["at"], _rotation(p)) for p in board["parts"]} if board else None
    ledger = []
    for p in observed["pins"]:
        ref = p["ref"]
        c = items.get(ref)
        require(c and (positions is None or ref in positions) and
                c["uid"] == p["uid"] and c["footprint"] == p["footprint"] and
                _matches_angle(c["angle"], positions[ref][1] if positions else 0) and
                type(c["layer"]) is int and c["layer"] == 1 and c["locked"] is False,
                "原生器件不符或已锁定 " + ref)
        if positions:
            require([_um(c["x"]), _um(c["y"])] == positions[ref][0], "器件位置不符 " + ref)
        ledger.append(dict(p, pins=[[n, None if net == "" else net] for n, net in p["pins"]],
                           pads=[[n, None if net == "" else net] for n, net, _ in c["pads"]]))
    actual = dict(components=ledger, source_sha256=source["source_sha256"])
    check = compare_pads(source, actual)
    require(check["consistent"], "原生器件或焊盘网表不符 " + str(check["checks"])[:220])
    return items


def _um(v):
    require(type(v) in (int, float) and abs(v) < 1000000, "原生 mil 坐标无效")
    return round(v*25.4)


def _placement(board, items, ink=None):
    from .board_labels import _gap2
    from .board_text import dimensions

    settings = (ink or {}).get("settings", {})
    enlarged = "designator_mil" in settings
    font = settings.get("designator_mil", 42)
    if enlarged and (type(font) is not int or not 42 < font <= 100):
        raise ValueError("位号字号须为大于 42 且不超过 100 的整数 mil")

    def envelope(p):
        body = p["box"]
        drawing = ink["boxes"].get(p["ref"], body) if ink else body
        return [op(a, b) for a, b, op in zip(body, drawing, (min, min, max, max))]

    boxes = {p["ref"]: envelope(p) for p in board["parts"]}
    points, reserved = [], list(boxes.values())
    w, h = board["board"][2:]
    if ink:
        reserved.extend(m["box"] for m in ink.get("marks", []))
        reserved.extend(ink.get("keepouts", []))
        for _, x, y, d, _ in board["vias"]:
            r = (d+1)//2
            reserved.append((x-r, y-r, x+r, y+r))
    for p in board["parts"]:
        ref = p["ref"]
        rotation = _rotation(p)
        l, b, r, t = boxes[ref]
        # Reserve one em per glyph plus stroke and margin. The actual
        # font still has to be checked in the host artwork.
        dx, dy = dimensions(ref, font) if enlarged else (1100*len(ref)+180, 1300)
        x, y = (l+r-dx)//2, (b+t-dy)//2
        candidates = [(x,t+300), (x,b-dy-300), (r+300,y), (l-dx-300,y)]
        if enlarged:
            # Slide along the same face without reducing either clearance.
            for step in range(50, min(10000, max(r-l, t-b)//2)+1, 50):
                for shift in (-step, step):
                    if l <= x+shift+dx//2 <= r:
                        candidates.extend(((x+shift,t+300), (x+shift,b-dy-300)))
                    if b <= y+shift+dy//2 <= t:
                        candidates.extend(((r+300,y+shift), (l-dx-300,y+shift)))
        for sx, sy in candidates:
            box = (sx, sy, sx+dx, sy+dy)
            if (min(sx,sy,w-sx-dx,h-sy-dy) >= 200 and
                    all(sx+dx+200 <= a or sy+dy+200 <= c or sx >= u+200 or sy >= v+200
                        for a,c,u,v in reserved)):
                if enlarged and any(_gap2(box, other) <= _gap2(box, boxes[ref])
                                    for name, other in boxes.items() if name != ref):
                    continue
                reserved.append(box)
                break
        else:
            raise ValueError("位号空间不足 " + ref)
        points.append([items[ref].get("id"), ref, *p["at"], sx, sy, font, 7, rotation])
    return points


def _coverage(lines):
    """Group by supporting line and merge only adjacent intervals on the same layer/net."""
    spans = defaultdict(list)
    for net, side, width, x, y, u, v in lines:
        require((x, y) != (u, v) and side in (1, 2) and width > 0, "无效的原生铜线")
        if x == u:
            axis, offset, endpoints = "v", x, (y, v)
        else:
            require(y == v or abs(x-u) == abs(y-v), "斜线不符")
            slope = (y-v)//(x-u)
            axis, offset, endpoints = slope, y-slope*x, (x, u)
        spans[net, side, width, axis, offset].append(sorted(endpoints))
    result = {}
    for key, pairs in spans.items():
        merged = result[key] = []
        for lo, hi in sorted(pairs):
            require(not merged or merged[-1][1] <= lo, "原生走线重复覆盖")
            if merged and merged[-1][1] == lo:
                merged[-1][1] = hi
            else:
                merged.append([lo, hi])
    return result


def _outline(path, board):
    require(len(path) == 11 and path[2] == "L", "板框路径不完整")
    coords = [_um(v) for v in path[:2]+path[3:]]
    points = list(zip(coords[::2], coords[1::2]))
    w, h = board["board"][2:]
    require(points[0] == points[-1] and set(points) == {(0, 0), (w, 0), (w, h), (0, h)}
            and all((x == u) != (y == v) for (x, y), (u, v) in zip(points, points[1:])),
            "原生板框不符")


def _designators(board, items, attributes, readback, legacy, ink=None, *, folio=False):
    """Compare the saved ATTRs, host readings and the approved label plan."""
    actual = [(uid, row) for uid, row in attributes.items() if row["key"] == "Designator"]
    require(actual and all(row["origin"] == "LEFT_BOTTOM" for _, row in actual), "位号缺失或锚点不符")
    if legacy and all(row["fontSize"] == 30 and row["strokeWidth"] == 5 for _, row in actual):
        # Early receipts predate label readings. Their immutable originals
        # used 30/5 mil and a different anchor. Never use this plan on writes.
        planned = {}
        for p in board["parts"]:
            ref = p["ref"]
            l, _, r, t = p["box"]
            require(_rotation(p) == 0, "早期位号记录只能对应零度器件")
            planned[items[ref]["id"]] = (ref, (l+r)//2-330*len(ref), t+250, 30, 5)
    else:
        if folio:
            from .board_labels import placement
            points = placement(board, items)
        else:
            points = _placement(board, items, ink)
        planned = {uid: (ref, sx, sy, font, width)
                   for uid, ref, _, _, sx, sy, font, width, _ in points}

    def collect(rows):
        owners = {}
        identifiers = {}
        for uid, row in rows:
            owner = row["parentId"]
            require(uid and uid not in identifiers and owner in planned and owner not in owners and
                    row["key"] == "Designator" and row["valueVisible"] is True and
                    row["keyVisible"] is False and row["layerId"] == 3 and
                    row["locked"] is row["mirror"] is row["reverse"] is False and
                    _matches_angle(row["angle"], 0), "位号归属、方向或可见性不符")
            identifiers[uid] = owner
            owners[owner] = (row["value"], _um(row["x"]), _um(row["y"]),
                             row["fontSize"], row["strokeWidth"])
        require(owners == planned, "位号文字、位置、字号或线宽不符")
        return owners, identifiers

    stored = collect(actual)
    if not legacy or "labels" in readback:
        require(isinstance(readback.get("labels"), list) and
                collect((row["id"], row) for row in readback["labels"]) == stored,
                "重开位号缺失或变化")


def _unconnected_pads(board, source, items, readback, indexed):
    """Bind the host's live blank net to explicit NC pins and every saved pad."""
    expected = {(p["ref"], pin): net for p in source["parts"] for pin, net in p["pins"]}
    planned = {(q["ref"], q["pin"]): q["net"] for q in board["pads"]}
    require(len(planned) == len(board["pads"]) and planned == expected and None in expected.values(),
            "空网缺少明确的未连接端点")
    # The host uses the empty string in both APIs. A missing/null value is not evidence.
    native = {k: "" if net is None else net for k, net in expected.items()}
    pins = {(p["ref"], pin): net for p in readback["pins"] for pin, net in p["pins"]}
    require(_components(source, readback, board) == items and pins == native, "重开空网端点不符")
    saved = {}
    for ref, part in items.items():
        for pin, net, pad in part["pads"]:
            require(net == native[ref, pin] and type(pad) is str and pad and
                    type(part["id"]) is str and part["id"], "未连接焊盘身份或网络不符")
            key = json.dumps(["PAD_NET", part["id"], pin, pad], ensure_ascii=False, separators=(",", ":"))
            saved[key] = dict(partitionId="", padNet=net, padLen=None, propagationDelay=None, attrsMap={})
    require(len(saved) == len(native) and saved == indexed["PAD_NET"], "存档焊盘网络不符")
    require(all(row["netName"] for k in ("LINE", "VIA") for row in indexed[k].values()),
            "存在空网铜线或过孔")


def _indexed(raw, pcb, board, source, items, readback, *, folio=None):
    indexed = defaultdict(dict)
    permitted = {"COMPONENT", "CANVAS", "NET", "PAD_NET", "META", "LAYER_PHYS", "ACTIVE_LAYER",
                 "SILK_OPTS", "POLY", "PRIMITIVE", "LAYER", "RULE_TEMPLATE", "RULE", "PREFERENCE",
                 "PANELIZE", "D3_ATTRIBUTE", "ATTR", "LINE", "VIA"}
    if folio is not None:
        permitted.add("PAD")
    docs = []
    # The editor retires the unnamed placeholder and its selector on import.
    # A named net, a live selector or a partial pair cannot use this exception.
    empty = ("NET", '["NET",""]')
    blank = {empty, ("RULE_SELECTOR", '["RULE_SELECTOR",["NET",""]]')}
    live = False
    retired = set()
    for (doc, uid), k, pid, data in _records(raw):
        if doc != "PCB":
            continue
        if k == "DOCHEAD":
            docs.append(uid)
        elif (k, pid) == empty and data is not None:
            # Compare canonical encodings, since Python would equate 1 and True.
            default = dict(netType=None, specialColor=None, retLine=True, differentialName=None,
                           isPositiveNet=False, equalLengthGroupName=None)
            require(not live and digest(data) == digest(default), "重复或非默认空网")
            live = True
        elif (k, pid) in blank:
            require(data is None and (k, pid) not in retired, "空网删除记录异常")
            retired.add((k, pid))
        elif k == "LINE" and data is None:
            # Replacement by the editor can leave a tombstone in the archive.
            indexed[k].pop(pid, None)
        else:
            require(k in permitted and data and pid not in indexed[k], "板内出现未核验对象 " + k)
            indexed[k][pid] = data
    require(not retired or retired == blank, "空网及其规则删除记录不成对")
    if folio is not None:
        from .folio_board import _bindings
        readback, embedded = _bindings(folio, board, readback)
        for uid, data in embedded.items():
            require(indexed["PAD_NET"].pop(uid, None) == data, "封装孔存档归网不符")
    if live or any(q["net"] is None for q in board["pads"]):
        require(live and not retired, "未连接脚缺少独立的默认空网")
        _unconnected_pads(board, source, items, readback, indexed)
    if indexed["NET"] or retired or live:
        expected_nets = {q["net"] for q in board["pads"] if q.get("net")}
        require(set(indexed["NET"]) == {json.dumps(["NET", n], ensure_ascii=False, separators=(",", ":"))
                                        for n in expected_nets}, "存档网络集合不符")
    require(docs == [pcb] and set(indexed["COMPONENT"]) == {p["id"] for p in items.values()}
            and indexed["RULE"] and not any(p["on"] for p in indexed["PANELIZE"].values()),
            "PCB 存档对象或规则不符")
    for part in board["parts"]:
        actual = indexed["COMPONENT"][items[part["ref"]]["id"]]
        require(actual["locked"] is False and type(actual["layerId"]) is int and actual["layerId"] == 1
                and _matches_angle(actual["angle"], _rotation(part))
                and actual["attrs"]["Unique ID"] == items[part["ref"]]["uid"] and
                [_um(actual["x"]), _um(actual["y"])] == part["at"], "原生存档器件变化 " + part["ref"])
    return indexed, readback


def _placed(raw, pcb, board, source, items, readback, outline, *, geometry=None, legacy=False,
            ink=None, mark_ids=None, folio=None):
    if folio is None:
        _pads(raw, board, source, items, geometry=geometry)
    else:
        from .folio_board import _embedded_pads
        _embedded_pads(raw, folio, items)
    indexed, readback = _indexed(raw, pcb, board, source, items, readback, folio=folio)
    if folio is not None:
        from .folio_board import _mounting
        _mounting(board, indexed["PAD"], readback)
    _designators(board, items, indexed["ATTR"], readback, legacy, ink, folio=folio is not None)
    layers = {p["layerId"] for p in indexed["LAYER"].values() if p["use"]}
    require({1, 2, 11} <= layers and not (layers & set(range(15, 47))), "非双面 PCB")
    require(outline in indexed["POLY"] and len(readback["border"]) == 1
            and readback["border"][0][0] == outline, "板框标识不符")
    if strokes(ink):
        require(3 in layers and type(readback.get("marks")) is list, "缺少重开顶面标识")
    verify_objects(ink, {k:v for k,v in indexed["POLY"].items() if k != outline},
                   ids=mark_ids, readback=readback.get("marks"))
    border = indexed["POLY"][outline]
    require(border["layerId"] == 11 and border["locked"] is False and border["width"] == 4,
            "板框层或线宽不符")
    _outline(border["path"], board)
    _outline(readback["border"][0][1], board)
    return indexed, readback


def _copper(indexed, readback, planned_lines, planned_vias):
    """Check persisted copper independently of API rounding of via diameters."""
    lines = []
    for p in indexed["LINE"].values():
        require(p["locked"] is False, "原生线段已锁定")
        lines.append([p["netName"], p["layerId"], *(_um(p[k]) for k in
                      ("width", "startX", "startY", "endX", "endY"))])
    expected = _coverage(planned_lines)
    require(_coverage(lines) == expected and _coverage(
        [[n, layer, *map(_um, coords)] for _, n, layer, *coords in readback["lines"]]) == expected,
        "原生线宽、网络、层或线段覆盖不一致")

    vias = []
    observed = {uid: row for uid, *row in readback["vias"]}
    require(len(observed) == len(readback["vias"]) and observed.keys() == indexed["VIA"].keys(),
            "原生过孔身份不符")
    for uid, p in indexed["VIA"].items():
        native = [p[k] for k in ("centerX", "centerY", "viaDiameter", "holeDiameter")]
        net, *values = observed[uid]
        # The API reports diameter and drill to 0.1 mil. The file retains 0.0001 mil.
        require(p["locked"] is False and p["viaType"] == "NORMAL" and p["netName"] == net
                and len(values) == 4 and all(abs(a-b) <= 0.051 for a, b in zip(values, native)),
                "原生过孔回读不符")
        vias.append([net, *map(_um, native)])
    require(sorted(vias) == sorted(planned_vias), "原生过孔位置、网络或尺寸不符")


def _archive(raw, pcb, board, source, items, readback, outline, *, geometry=None, legacy=False,
             ink=None, mark_ids=None, folio=None):
    indexed, readback = _placed(raw, pcb, board, source, items, readback, outline,
                                geometry=geometry, legacy=legacy, ink=ink, mark_ids=mark_ids,
                                folio=folio)
    _copper(indexed, readback, board["lines"], board["vias"])
    return digest(indexed["RULE"])


def _check_rules(readback):
    drc = readback["drc"]
    groups = drc["groups"]
    require(len(groups) == len(_GROUPS) and {g["name"] for g in groups} == _GROUPS and
            drc["state"] == "passed" and drc["violations"] == [] and all(
                type(n) is int and n == 0 for n in (drc["totalCount"], drc["failedItems"],
                readback["ratlines"], *(g["count"] for g in groups))),
            "重开检查未通过，请核对飞线、原生 DRC 明细和规则组")


def _drills(raw, *, precise=False):
    """Read the guarded decimal, metric plated-through drill subset of the native export."""
    from decimal import Decimal

    require(isinstance(raw, bytes) and raw.isascii(), "原生钻孔文件编码不符")
    rows = raw.decode("ascii").splitlines()
    require(rows and rows[0] == ";TYPE=PLATED" and rows[-1] == "M30", "原生钻孔类型或结束符不符")
    i = 1
    if rows[i] in (";Layer: PTH_Through", ";Layer: PTH_Through_Via"):
        i += 1
    while rows[i].startswith((";EasyEDA Pro ", ";Gerber Generator version ")):
        i += 1
    require(rows[i:i+2] == ["M48", "METRIC,LZ,0000.00000"], "原生钻孔头或单位不符")
    i += 2
    tools = {}
    num = r"([0-9]{1,4}\.[0-9]{1,5})"
    while rows[i] != "%":
        note = re.fullmatch(r";Hole size (\d{1,4}) = " + num + " METRIC", rows[i])
        if note:
            i += 1
        definition = re.fullmatch(r"T(\d{1,4})C" + num, rows[i])
        require(definition, "原生钻孔刀具定义不符")
        key, diameter = int(definition[1]), Decimal(definition[2])*1000
        require(key and key not in tools and diameter > 0, "钻孔刀具重复或孔径无效")
        require(not note or (int(note[1]) == key and Decimal(note[2])*1000 == diameter),
                "钻孔刀具与孔径说明不符")
        tools[key] = diameter
        i += 1
    require(tools and rows[i:i+3] == ["%", "G05", "G90"], "原生钻孔模式或坐标格式不符")
    used, positions, holes = set(), set(), Counter()
    tool, pending = None, False
    for row in rows[i+3:-1]:
        select = re.fullmatch(r"T(\d{1,4})", row)
        if select:
            key = int(select[1])
            require(not pending and key in tools, "未声明或空的钻孔刀组")
            used.add(key)
            tool, pending = tools[key], True
            continue
        hit = re.fullmatch("X" + num + "Y" + num, row)
        require(hit and tool, "原生钻孔坐标或指令不符")
        point = (Decimal(hit[1])*1000, Decimal(hit[2])*1000)
        require(point not in positions, "重复钻孔位置")
        positions.add(point)
        values = (*point, tool)
        holes[values if precise else tuple(map(round, values))] += 1
        pending = False
    require(not pending and used == tools.keys(), "钻孔刀组无对应孔位")
    return holes


def _gerber(result, board):
    data = b64decode(result["data"], validate=True)
    require(len(data) == result["size"] <= 5500000, "Gerber 文件长度不符")
    return check_gerber(data, board)


def check_gerber(data, board):
    def outline(content):
        # The editor emits a 4 mil circular stroke. Check its centreline in
        # 0.01 um ticks, without rounding the coordinates to whole um.
        rows = content.rstrip(b"\r\n").splitlines()
        require(rows and rows[0] == b"G04 Layer: BoardOutlineLayer*" and rows[-1] == b"M02*",
                "原生板框层标识或结束符不符")
        body = [r for r in rows[1:-1] if r and not re.fullmatch(rb"G04 (?!Layer:)[^*]*\*", r)]
        require(body[:2] == [b"%FSLAX45Y45*%", b"%MOMM*%"], "原生板框坐标格式不符")
        i, tools = 2, {}
        while i < len(body) and body[i].startswith(b"%ADD"):
            m = re.fullmatch(rb"%ADD([1-9]\d{1,4})C,(\d{1,4})(?:\.(\d{1,5}))?\*%", body[i])
            require(m and m[1] not in tools, "原生板框光圈定义无效")
            diameter = int(m[2])*100000 + int((m[3] or b"").ljust(5, b"0"))
            require(diameter > 0, "原生板框光圈尺寸无效")
            tools[m[1]] = diameter
            i += 1
        require(len(body) == i+7 and body[i] == b"G75*", "原生板框指令不完整或有额外图元")
        active = re.fullmatch(rb"G54D(\d+)\*", body[i+1])
        require(active and tools.get(active[1]) == 10160, "原生板框光圈或线宽不符")
        points = []
        for j, row in enumerate(body[i+2:]):
            draw = re.fullmatch(rb"G01X(\d{1,9})Y(\d{1,9})D0([12])\*", row)
            require(draw and draw[3] == (b"2" if not j else b"1"), "原生光绘板框绘制指令不符")
            points.append((int(draw[1]), int(draw[2])))
        bounds = board["board"]
        require(len(bounds) == 4 and all(type(v) is int for v in bounds) and bounds[:2] == [0, 0],
                "原生光绘板框原点或坐标格式不符")
        w, h = (x*100 for x in bounds[2:])
        require(w > 0 and h > 0 and points[0] == points[-1] and
                set(points) == {(0, 0), (w, 0), (0, h), (w, h)} and
                all((x == u) != (y == v) for (x, y), (u, v) in zip(points, points[1:])),
                "原生光绘板框尺寸或边界顺序不符")

    require(0 < len(data) <= 5500000, "Gerber 文件长度不符")
    with ZipFile(BytesIO(data)) as z:
        names = {n.upper() for n in z.namelist()}
        require(len(names) == len(z.infolist()) <= 64 and all(
            n == PurePosixPath(n).name and "\\" not in n and ":" not in n and n not in (".", "..")
            for n in names) and sum(i.file_size for i in z.infolist()) <= 64000000 and not z.testzip(),
            "原生 Gerber 压缩包不完整")
        required = {".GKO", ".GTL", ".GTS"}
        if any(p["drill"] for p in board["pads"]) or board["vias"] or any(
                s[1] == 2 for s in board["lines"]):
            required.add(".GBL")
        if any(p["drill"] for p in board["pads"]):
            required.add(".GBS")
        if any(not p["drill"] for p in board["pads"]):
            required.add(".GTP")
        for suffix in required:
            members = [n for n in z.namelist() if n.upper().endswith(suffix)]
            require(len(members) == 1, "原生光绘层缺失或重复 " + suffix)
            member = members[0]
            content = z.read(member)
            require(b"%MOMM*%" in content and b"%FSLAX45Y45*%" in content and
                    content.strip().endswith(b"M02*"), "原生光绘层不完整 " + suffix)
            if suffix == ".GKO":
                outline(content)
        holes = Counter((*p["at"], p["drill"]) for p in board["pads"] if p["drill"])
        vias = Counter((x, y, d) for _, x, y, _, d in board["vias"])
        holes.update(vias)
        drills = {n.upper(): n for n in z.namelist() if n.upper().endswith(".DRL")}
        main, supplement = "DRILL_PTH_THROUGH.DRL", "DRILL_PTH_THROUGH_VIA.DRL"
        expected = {main} if holes else set()
        require(drills.keys() == expected or (vias and drills.keys() == {main, supplement}),
                "钻孔层清单与预期不符")
        if holes:
            raw = z.read(drills[main])
            require(raw.splitlines()[1:2] != [b";Layer: PTH_Through_Via"], "钻孔主表层别不符")
            exact = _drills(raw, precise=True)
            require(Counter(tuple(map(round, p)) for p in exact) == holes, "原生光绘钻孔位置或孔径不符")
            if supplement in drills:
                raw = z.read(drills[supplement])
                require(raw.splitlines()[1:2] == [b";Layer: PTH_Through_Via"] and
                        _drills(raw, precise=True) == Counter(p for p in exact if tuple(map(round, p)) in vias),
                        "原生过孔副表与钻孔主表不符")
    return data


def _unchanged(folder, expected, snapshot, target, *, pages=1):
    require(fingerprint(folder, pages=pages) == expected, "原件发生变化")
    return _protected(snapshot, files_of(target, pages=pages))


def _protected(snapshot, now):
    require(now.keys() == snapshot.keys() and all(
        now[name] == value for name, value in snapshot.items() if not name.endswith((".epcb2", ".eprj3"))),
        "原理图或其他文件被改动")
    # A PCB save can update its own index entry. Other document identities,
    # versions and project settings must stay exactly as in the approved source.
    def protected(fileset):
        index = decode(fileset["Circuit.eprj3"].decode("utf-8-sig"))
        pcb, = index["profile"]["pcbs"].values()
        for field in ("version", "updateTime"):
            pcb.pop(field, None)
        return index

    require(protected(now) == protected(snapshot), "原生工程索引发生范围外变化")
    return _document(now, ".epcb2")


def _write(project, key, source, board, ink=None):
    with project.opened():
        imported = _invoke(project, key, "import")
        store(project.folder, "native-import.json", imported)
        items = _components(source, imported)
        points = _placement(board, items, ink)
        marks = strokes(ink)
        extra = {}
        if "designators" in (ink or {}):
            require([row[1:] for row in points] == ink["designators"], "位号排位与预览不符")
            extra["designatorMil"] = ink["settings"]["designator_mil"]
        placed = _invoke(project, key, "place", board=board["board"], points=points,
                         **extra, **({"marks":marks} if marks else {}))
        store(project.folder, "native-place.json", dict(placed, points=points))
        mark_ids = placed.get("marks", [])
        require(type(mark_ids) is list and len(set(mark_ids)) == len(mark_ids) == len(marks)
                and all(type(uid) is str and uid and uid != placed["outline"] for uid in mark_ids),
                "引脚标识回执不完整")
        for op in ("vias", "lines"):
            # The editor may split tracks as later segments arrive. Compare final
            # geometry instead of assuming that the receipt count remains stable.
            for i in range(0, len(board[op]), 100):
                rows = board[op][i:i+100]
                receipt = _invoke(project, key, op, rows=rows)
                store(project.folder, f"native-{op}-{i}.json", receipt)
                require(len(rows) == len(receipt["ids"]) and all(receipt["ids"]), "铜线或过孔回执不完整")
    return placed["outline"], {ref: c["id"] for ref, c in items.items()}, mark_ids


def _derived(snapshot, board, source, settings, approved=None, *, keepouts=(), revision=None):
    """Derive a closed blank project before import, without editing a PCB instance."""
    from .footprint_patch import prepare
    from .ink_output import check_layout
    name, = [k for k in snapshot if k.endswith(".esch2")]
    if "clarity" in settings and "marks" not in settings:
        raise ValueError("引脚辨识距离须同时指定标识")
    if "indexes" in settings:
        from .board_index import requests
        square = {(c["ref"], c["pin"]) for c in (revision or {}).get("changes", [])
                  if c.get("shape") == "rect"}
        ensure_index = requests(board, settings["indexes"])
        require(all((ref, row["pin"]) in square for ref, row in ensure_index.items()),
                "首脚分隔线修订须绑定同次方盘修订")
    footprint = {k:v for k,v in settings.items() if k not in ("marks", "clarity", "designator_mil")}
    data, plan = prepare(snapshot[name], board, source, footprint)
    if revision is not None:
        require(revision["after_sha256"] == plan["before_sha256"], "通孔修订与丝印源不符")
        plan["pth"] = revision
    check_layout(board, plan)
    if "marks" in settings or "designator_mil" in settings:
        plan["settings"] = settings
        plan["keepouts"] = list(keepouts) if approved is None else approved["keepouts"]
    if "marks" in settings:
        plan["marks"] = plan_marks(board, plan, plan["keepouts"])
    if "designator_mil" in settings:
        points = _placement(board, {p["ref"]:{} for p in board["parts"]}, plan)
        plan["designators"] = [row[1:] for row in points]
    derived = {**snapshot, name: data}
    plan["bindings"] = [{k: p[k] for k in ("ref", "footprint")} for p in source["parts"]]
    plan["project_sha256"] = digest({k: sha256(v).hexdigest() for k, v in derived.items()})
    require(approved is None or digest(plan) == digest(approved), "封装通孔或丝印预览已变化"
            if revision is not None else "封装丝印预览已变化")
    return derived, plan


def _embedded(snapshot, raw, source):
    from .footprint_patch import check_embedded
    check_embedded(_document(snapshot, ".esch2"), raw, source)


def check_ink(board, data, plan):
    from .board_process import profile
    from .board_silk import inspect_silk
    from .ink_drill import check
    from .ink_output import check_changes
    limits = profile("jlc-green-1oz")["minimum"]
    if "pth" in plan:
        from .board_layers import verify_layers
        changed = {(p["ref"], p["pin"]) for p in plan["pth"]["changes"]}
        changed.update((p["ref"], p["pin"]) for p in plan["pth"].get("masks", []))
        differences = verify_layers(board, data)["mask_differences"]
        require(not any((r["ref"], r["pin"]) in changed for r in differences),
                "修订焊盘的实际阻焊开窗尺寸或形状不符")
        if "rect_windows" in plan["pth"]:
            from .board_windows import exact_centres
            exact_centres(board, data, plan["pth"]["rect_windows"])
    silk = inspect_silk(board, data)
    require(silk["complete"] and silk["status"] != "blocked" and
            (silk["min_width_um"] or 0) >= limits["silk_line"] and
            (silk["min_mask_gap_um"] or 0) >= limits["silk_mask"],
            "原生丝印实测未达标，请核对导出记录 " +
            str((silk["min_width_um"], silk["min_mask_gap_um"], silk["issues"])))
    result = dict(segments=check_changes(board, data, plan),
                  width_um=silk["min_width_um"], gap_um=silk["min_mask_gap_um"],
                  edge_um=silk["min_edge_gap_um"], drill=check(data, board))
    if "designator_mil" in plan.get("settings", {}):
        from .board_text import measure
        points = _placement(board, {p["ref"]:{"id":p["ref"]} for p in board["parts"]}, plan)
        require([row[1:] for row in points] == plan.get("designators"), "位号排位与归档不符")
        result["text_heights_um"] = measure(data, points, limits["text"])
    return result


def preflight(folder, source_sha256, board, settings=None, *, keepouts=(), pth=None):
    """Read a closed blank board and reject incompatible sources before confirmation."""
    try:
        require(pth is None or settings is not None, "通孔修订须联检丝印")
        _, source, snapshot, _, revision = _source(folder, source_sha256, board, pth=pth)
        if settings is not None:
            return _derived(snapshot, board, source, settings, keepouts=keepouts, revision=revision)[1]
    except (AttributeError, KeyError, TypeError, IndexError, StopIteration) as exc:
        raise ValueError("未找到可核实的空白 PCB、图页或焊盘") from exc


def _evidence(saved, name):
    path = saved / ("native-" + name + ".json")
    require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1 and
            path.stat().st_size <= 8000000, "缺少独立的板级证据 " + name)
    return decode(path.read_text("utf8"))


def recovery(folder, source_sha256, board, saved, *, ink=None):
    """Bind a read-only retry to already persisted copper and its first readback."""
    saved = run_folder(saved)
    key, source, snapshot, geometry, revision = _source(
        folder, source_sha256, board, restoring=True, pth=(ink or {}).get("pth", {}).get("settings"))

    expected = fingerprint(saved)
    if ink:
        snapshot, ink = _derived(snapshot, board, source, ink["settings"], ink, revision=revision)
        require(digest(_evidence(saved, "silk")) == digest(ink), "原生丝印修正记录不符")
    else:
        require(not (saved/"native-silk.json").exists(), "恢复需原封装丝印约束")
    require(_evidence(saved, "source") == dict(board=board, source=source), "原生恢复来源不符")
    before = _components(source, _evidence(saved, "import"))
    placed = _evidence(saved, "place")
    outline = placed["outline"]
    observed = _evidence(saved, "readback")
    legacy = ("points" not in placed and "labels" not in observed
              and all(_rotation(p) == 0 for p in board["parts"]))
    require(not (legacy and ink) and (legacy or placed.get("points") == _placement(board, before, ink)),
            "位号布局回执变化")
    _check_rules(observed)
    items = _components(source, observed, board)
    ids = {ref: c["id"] for ref, c in before.items()}
    require(ids == {ref: c["id"] for ref, c in items.items()}, "恢复前器件身份有变化")
    raw = _unchanged(folder, source_sha256, snapshot, saved)
    if ink:
        _embedded(snapshot, raw, source)
    rules = _archive(raw, key["pcb"], board, source, items, observed, outline,
                     geometry=geometry, legacy=legacy, ink=ink, mark_ids=placed.get("marks"))
    require(fingerprint(saved) == expected, "核验期间待恢复副本发生变化")
    return dict(folder=saved.name, project_sha256=expected, readback_sha256=digest(observed),
                ids=ids, outline=outline, rules=rules, legacy_labels=legacy,
                **({"mark_ids":placed["marks"]} if strokes(ink) else {}))


def _export_receipt(saved, target, source_sha256, board, checked, ink, bridge):
    """Verify creation evidence on the written board and exported bytes on the read-only copy."""
    observed = _evidence(saved, "readback")
    require(not checked["legacy_labels"] and checked["readback_sha256"] == digest(observed),
            "导出证据不完整")
    for op in ("vias", "lines"):
        ids = []
        for i in range(0, len(board[op]), 100):
            chunk = _evidence(saved, f"{op}-{i}")["ids"]
            require(type(chunk) is list and len(chunk) == len(board[op][i:i+100])
                    and all(type(v) is str and v for v in chunk), "原生铜回执不完整")
            ids.extend(chunk)
        # The editor may split lines. Only vias retain an exact ID correspondence.
        require(len(set(ids)) == len(ids) and
                (op != "vias" or set(ids) == {row[0] for row in observed["vias"]}), "原生铜身份不符")
    data = _gerber(_evidence(target, "export"), board)
    expected = dict(mode="eda", status="review_required", release_allowed=False,
                    folder=target.as_posix(), project_sha256=checked["project_sha256"],
                    board_sha256=digest(board), source_sha256=source_sha256,
                    gerber_sha256=sha256(data).hexdigest(), bridge=bridge,
                    rules_sha256=checked["rules"], readback_sha256=checked["readback_sha256"],
                    components=len(checked["ids"]), pads=len(board["pads"]), lines=len(observed["lines"]),
                    vias=len(observed["vias"]), ratlines=observed["ratlines"],
                    drc_errors=observed["drc"]["totalCount"])
    if ink:
        expected.update(footprint_silk=ink, measured_silk=check_ink(board, data, ink))
        if strokes(ink):
            expected["mark_ids"] = checked["mark_ids"]
    return expected


def check_export(folder, source_sha256, board, receipt, *, ink=None):
    """Verify a direct export after an interrupted archive, without opening any project."""
    saved = run_folder(receipt["folder"])
    require(digest(_evidence(saved, "report")) == digest(receipt), "导出报告与回执不符")
    checked = recovery(folder, source_sha256, board, saved, ink=ink)
    require(receipt["bridge"].split(".")[:3] == ["4", "1", "128"], "导出证据不完整")
    expected = _export_receipt(saved, saved, source_sha256, board, checked, ink, receipt["bridge"])
    require(digest(expected) == digest(receipt), "原生导出证据与存档不一致")


def recheck_recovery(folder, source_sha256, board, checked, exported, gerber_sha256, ink):
    """Recompute a missing silk report only from two independently persisted host reads."""
    saved = run_folder("runs/" + checked["folder"])
    target = run_folder(exported)
    require(ink and target not in (folder, saved) and not (target/"native-report.json").exists()
            and not any(target.glob("native-import*")) and not any(target.glob("native-place*"))
            and not any(target.glob("native-lines-*")) and not any(target.glob("native-vias-*")),
            "需要未完成报告的只读恢复副本")
    require(fingerprint(target) == fingerprint(saved) == checked["project_sha256"]
            and digest(_evidence(target, "source")) == digest(_evidence(saved, "source"))
            and digest(_evidence(target, "silk")) == digest(ink), "恢复导出来源不符")
    first, second = (_evidence(p, "readback") for p in (saved, target))
    _check_rules(second)

    def invariant(data):
        return digest(dict(data, drc={k:v for k,v in data["drc"].items() if k != "checkedAt"}))

    require(digest(first) == checked["readback_sha256"] and invariant(first) == invariant(second),
            "两次原生重开结果不符")
    result = _export_receipt(saved, target, source_sha256, board, checked, ink, None)
    archive = target/"Gerber.zip"
    require(archive.resolve() == archive and archive.is_file() and archive.stat().st_nlink == 1
            and archive.stat().st_size <= 5500000 and
            sha256(archive.read_bytes()).hexdigest() == gerber_sha256 == result["gerber_sha256"],
            "恢复导出光绘与独立摘要不符")
    return dict(result, readback_sha256=digest(second), initial_readback_sha256=digest(first),
                resumed_sha256=checked["project_sha256"], offline_rechecked=True)


def apply(folder, source_sha256, board, *, resume=None, ink=None):
    """The caller binds approval to the source and complete preview before calling."""
    from .live_control import current

    folder = run_folder(folder)
    controller = current.get()
    journal = getattr(controller, "board_journal", None)
    visual = None
    key, source, snapshot, geometry, revision = _source(
        folder, source_sha256, board, restoring=bool(resume), pth=(ink or {}).get("pth", {}).get("settings"))
    expected = source_sha256
    if ink:
        snapshot, ink = _derived(snapshot, board, source, ink["settings"], ink, revision=revision)
        expected = ink["project_sha256"]
    Project.probe_pcb()
    if journal is not None:
        from .board_visual import Plan
        require(resume is None, "只读导出恢复不能用于前台绘制")
        visual = Plan(folder, key, source, snapshot, geometry, board, ink)
        if journal.resume is not None:
            visual.validate(journal.resume)
            expected = journal.resume["sha256"]
            project = restore(journal.resume["data"], expected)
        else:
            project = restore(snapshot, expected)
    elif resume:
        saved = run_folder("runs/" + resume["folder"])
        require(recovery(folder, source_sha256, board, saved, ink=ink) == resume, "恢复预览失效")
        project = clone(saved, resume["project_sha256"])
    elif ink:
        project = restore(snapshot, expected)
    else:
        project = clone(folder, source_sha256)
    target = project.folder
    try:
        version = project.check_host()
        require(version.split(".")[:3] == ["4", "1", "128"], "尚未核验此 PCB 桥接版本")
        store(target, "native-source.json", dict(source=source, board=board))
        if ink:
            store(target, "native-silk.json", ink)
        require(fingerprint(folder) == source_sha256, "原理图发生变化")
        if resume:
            require(fingerprint(target) == resume["project_sha256"], "只读副本来源变化")
            outline, ids, mark_ids = resume["outline"], resume["ids"], resume.get("mark_ids", [])
        else:
            require(fingerprint(target) == expected, "写入前工程变化")
            if visual:
                project, checkpoint = visual.perform(controller, project)
                target = project.folder
                receipt = checkpoint[2]
                outline = receipt["placed"]["outline"]
                mark_ids = receipt["placed"].get("marks", [])
                ids = {row["ref"]:row["id"] for row in receipt["imported"]["items"]}
            else:
                outline, ids, mark_ids = _write(project, key, source, board, ink)
        raw = _unchanged(folder, source_sha256, snapshot, target)
        if ink:
            _embedded(snapshot, raw, source)
        sha = fingerprint(target)
        if visual:
            require(sha == checkpoint[1], "重开前 PCB 保存点变化")
        with (project.opened(visible=True) if visual else project.opened()):
            live = dict(live=visual.focus(project, len(visual.steps), checkpoint)) if visual else {}
            readback = _invoke(project, key, "read", **live, **({"withMarks":True} if mark_ids else {}))
            store(target, "native-readback.json", readback)
            _check_rules(readback)
            items = _components(source, readback, board)
            require({ref: c["id"] for ref, c in items.items()} == ids, "重开器件身份变化")
            require("labels" in readback, "重开回读缺少位号")
            rules = _archive(raw, key["pcb"], board, source, items, readback, outline,
                             geometry=geometry, legacy=bool(resume and resume.get("legacy_labels")),
                             ink=ink, mark_ids=mark_ids)
            if resume:
                require(resume["rules"] == rules, "恢复后规则发生变化")
            if visual:
                require(receipt["rules"] == rules, "重开 PCB 规则发生变化")
            exported = _invoke(project, key, "gerber", **live)
            store(target, "native-export.json", exported)
            data = _gerber(exported, board)
            if visual:
                project.handoff = True
        _unchanged(folder, source_sha256, snapshot, target)
        require(fingerprint(target) == sha, "重开或导出时工程发生变化")
        with (target/"Gerber.zip").open("xb") as stream:
            stream.write(data)
        report = dict(mode="eda", status="review_required", release_allowed=False,
                      folder=target.as_posix(), project_sha256=sha, board_sha256=digest(board),
                      source_sha256=source_sha256, gerber_sha256=sha256(data).hexdigest(),
                      bridge=version, rules_sha256=rules, readback_sha256=digest(readback),
                      components=len(items), pads=len(board["pads"]), lines=len(readback["lines"]),
                      vias=len(readback["vias"]), ratlines=readback["ratlines"],
                      drc_errors=readback["drc"]["totalCount"])
        if ink:
            report.update(footprint_silk=ink, measured_silk=check_ink(board, data, ink))
            if mark_ids:
                report["mark_ids"] = mark_ids
        if resume:
            require(fingerprint(saved) == resume["project_sha256"], "原有 PCB 发生变化")
            report["resumed_sha256"] = resume["project_sha256"]
        store(target, "native-report.json", report)
        return report
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError,
            IndexError, BadZipFile) as exc:
        target = getattr(visual, "target", target)
        raise EdaError(f"PCB 副本 {target.name} 已保留，禁止重放 · {exc}") from exc
