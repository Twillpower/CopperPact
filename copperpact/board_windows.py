"""Derive explicit solder-mask rectangles on the local footprint, never on copper."""
from collections import defaultdict
from math import ceil

from .board_source import _um
from .contract import canonical, decode, digest, fields, string
from .footprint_patch import _documents, _replace
from .sheet import ensure


_SIDES = {"GTS": (5, "TOP_SOLDER_MASK"), "GBS": (6, "BOT_SOLDER_MASK")}


def requests(settings, holes, masks):
    if "rect_windows" not in settings:
        return {}
    rows = settings["rect_windows"]
    ensure(type(rows) is list and 0 < len(rows) <= 128, "需要显式矩形阻焊窗明细")
    result = {}
    for item in rows:
        fields(item, ("ref", "pin", "faces"))
        key = item["ref"], item["pin"]
        for name in key:
            string(name, 64)
        ensure(key not in result and (key in masks or holes.get(key, {}).get("shape") == "rect"),
               "矩形阻焊窗重复或未绑定同次修订的方盘或顶贴盘")
        ensure(item["faces"] == (["GTS"] if key in masks else ["GTS", "GBS"]), "矩形阻焊窗板面不符")
        result[key] = item["faces"]
    return result


def suppress(body):
    # Suppress the automatic aperture on the addressed faces. Never change
    # the copper definition, the via plating or either paste expansion.
    pad = body["defaultPad"]
    ensure(pad["padType"] == "RECT" and type(pad.get("radius", 0)) in (int, float)
           and pad.get("radius", 0) == 0
           and min(_um(pad["width"]), _um(pad["height"])) > 0, "阻焊窗需要直角矩形铜盘")
    value = -ceil(max(pad["width"], pad["height"])*500000)/1000000
    return dict(topSolderExpansion=value, **({"bottomSolderExpansion":value} if body["hole"] else {}))


def _path(body, margin):
    # The planner rounds the pad centre in the local frame before applying
    # component rotation. Rotation of the pad itself only swaps the sizes.
    x, y = _um(body["centerX"]), _um(body["centerY"])
    pad = body["defaultPad"]
    w, h = _um(pad["width"]), _um(pad["height"])
    ensure(type(body["padAngle"]) in (int, float) and body["padAngle"] % 90 == 0,
           "矩形开窗仅支持正交焊盘")
    if body["padAngle"] % 180:
        w, h = h, w
    l, b, r, t = [round(v/25.4, 6) for v in
                  (x-w/2-margin, y-h/2-margin, x+w/2+margin, y+h/2+margin)]
    return [[l,b,"L",l,t,r,t,r,b,l,b]]


def _fills(records, wanted, margin, check):
    layers = {_SIDES[face] for faces in wanted.values() for face in faces}
    for layer, kind in layers:
        matches = [(h, v) for _, h, v in records if h["type"] == "LAYER" and
                   (v.get("layerId") == layer or v.get("layerType") == kind or
                    h["id"] == f'["LAYER",{layer}]')]
        ensure(len(matches) == 1, "缺失或重复的阻焊层定义")
        head, row = matches[0]
        ensure(head["id"] == f'["LAYER",{layer}]' and row["layerType"] == kind and
               row.get("layerId", layer) == layer and row.get("use") is True and
               row.get("locked") is False, "阻焊层定义不符、已锁定或未启用")
    existing, base, pads = [], [], {}
    for i, head, row in records:
        kind = head["type"]
        if kind != "LAYER" and row.get("layerId") in (5, 6):
            ensure(check and kind == "FILL", "封装另有阻焊图元")
            existing.append((head, row))
        else:
            base.append((head, row))
        if kind == "PAD" and row["num"] in wanted:
            pads[row["num"]] = (i, row)
    ensure(pads.keys() == wanted.keys(), "显式开窗焊盘缺失")
    # Allocate fresh identities in this footprint only. Do not renumber
    # original objects or reuse any ticket reserved by its document header.
    ensure(all(type(h.get("ticket")) is int and h["ticket"] >= 0 and
               type(row.get("zIndex", 0)) is int for h, row in base), "封装记录序号无效")
    busy = {h["ticket"] for h, _ in base}
    ticket = max((h["ticket"] for h, _ in base if h["type"] not in ("DOCHEAD", "META")), default=0)
    z = max(row.get("zIndex", 0) for _, row in base)
    edits, expected = {}, []
    for pin, faces in wanted.items():
        i, body = pads[pin]
        edits[i] = suppress(body)
        ensure(("GBS" in faces) == (body["hole"] is not None), "阻焊窗与焊盘层数不符")
        for face in faces:
            layer, _ = _SIDES[face]
            ticket += 1
            while ticket in busy:
                ticket += 1
            z += 1
            uid = digest(["mask", pin, layer])[:16]
            ensure(not any(h.get("id") == uid for h, _ in base), "阻焊填充标识冲突")
            expected.append((dict(type="FILL", ticket=ticket, id=uid),
                             dict(groupId=0, netName="", layerId=layer, width=0.2, fillStyle="SOLID",
                                  path=_path(body, margin), locked=False, zIndex=z,
                                  isBridgingCopper=False, networkList=[], refs=[])))
    if check:
        ensure(digest(existing) == digest(expected), "归档矩形阻焊图元与批准范围不符")
    return edits, expected


def windows(raw, refs, selected, margin, *, check=False):
    """Preflight and archive use identical local geometry and an exact object inventory."""
    if not selected:
        return raw
    ensure(type(margin) is int and margin > 0, "显式阻焊窗需要正外扩")
    by_uid = defaultdict(dict)
    for (ref, pin), faces in selected.items():
        uid = refs[ref]
        ensure(list(refs.values()).count(uid) == 1, "拒绝改动共享阻焊模板")
        by_uid[uid][pin] = faces
    lines, docs = _documents(raw, set(by_uid))
    for uid, wanted in by_uid.items():
        records = docs[uid]
        edits, fills = _fills(records, wanted, margin, check)
        if check:
            for i, _, body in records:
                if i in edits:
                    ensure(all(body[k] == v for k, v in edits[i].items()), "归档自动开窗未关闭")
            continue
        for i, _, row in records:
            if i in edits:
                lines[i] = _replace(lines[i], edits[i])
                actual = decode(lines[i].partition("||")[2].rstrip().removesuffix("|"))
                ensure(digest(actual) == digest(dict(row, **edits[i])), "显式开窗改变其他焊盘属性")
        last = records[-1][0]
        lines[last] += "".join("\n" + canonical(h) + "||" + canonical(row) + "|" for h, row in fills)
    if check:
        return raw
    derived = "\n".join(lines).encode("utf8")
    return windows(derived, refs, selected, margin, check=True)


def exact_centres(board, data, selected):
    """After verify_layers, reject even a sub-micrometre shift of a requested rectangle."""
    from io import BytesIO
    from zipfile import ZipFile
    from .board_layers import _parse

    pads = {(p["ref"], p["pin"]): p for p in board["pads"]}
    with ZipFile(BytesIO(data)) as archive:
        for face in _SIDES:
            wanted = [pads[row["ref"], row["pin"]] for row in selected if face in row["faces"]]
            if not wanted:
                continue
            files = [name for name in archive.namelist() if name.upper().endswith("." + face)]
            ensure(len(files) == 1, "显式阻焊层缺失或重复")
            flashes, tracks = _parse(archive.read(files[0]), face, precise=True)
            for pad in wanted:
                w, h = (n+2*board["rules"]["mask"] for n in pad["size"])
                ensure(not tracks and flashes.get(tuple(pad["at"])) == ("rect", w, h, 0),
                       f'{face} {pad["ref"]}.{pad["pin"]} 显式矩形开窗中心或轮廓不符')
