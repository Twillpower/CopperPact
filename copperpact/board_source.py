"""Bind a board to closed, checked native sheet data, including the actual drill geometry."""

from copy import deepcopy
from math import ceil, floor, isfinite

from .contract import decode, digest, fields
from .pageguard import device_attributes
from .revision import snapshot
from .sheet import ensure
from .workspace import files_of, fingerprint


def _number(x):
    ensure(type(x) in (int, float) and abs(x) < 1_000_000 and isfinite(x), "无效封装尺寸")
    return x


def _um(mil):
    return round(_number(mil) * 25.4)


def _body(doc, obj):
    # Layer 48 is a physical body outline, not the pad envelope. Reject
    # arbitrary curves and cutouts rather than underestimating the clearance.
    path = obj["path"]
    if path and isinstance(path[0], list):
        ensure(len(path) == 1, "不支持多轮廓本体")
        path = path[0]
    ensure(len(path) >= 9 and path[2] == "L" and path[:2] == path[-2:], "不支持未闭合或曲线外廓")
    xy = [_number(v) for v in path[:2] + path[3:]]
    ensure(len(xy) % 2 == 0, "本体轮廓坐标不完整")
    margin = _number(obj["width"]) / 2
    ensure(margin >= 0, "本体轮廓宽度无效")
    doc["boxes"].append([floor((min(xy[i::2])-margin)*25.4) for i in (0, 1)] +
                        [ceil((max(xy[i::2])+margin)*25.4) for i in (0, 1)])


def _footprints(raw, in_use):
    result = {}
    doc = None
    for line in raw.decode("utf-8-sig").splitlines():
        if not line.strip():
            continue
        header, sep, text = line.strip().partition("||")
        ensure(sep, "图纸记录不完整")
        kind = decode(header)["type"]
        text = text.removesuffix("|")
        if kind == "DOCHEAD":
            head = decode(text)
            doc = None
            if head["docType"] == "FOOTPRINT" and head["uuid"] in in_use:
                ensure(head["uuid"] not in result, "重复封装身份")
                doc = result[head["uuid"]] = dict(pads={}, boxes=[])
        elif doc is not None and text:
            data = decode(text)
            if kind == "META":
                ensure("source" not in doc, "封装来源重复")
                doc.update(source=data["source"].split("|")[0], package=data["title"])
            elif kind == "PAD":
                pin = data["num"]
                ensure(pin not in doc["pads"], "重复焊盘 " + str(pin))
                doc["pads"][pin] = data
            elif kind in ("POLY", "FILL") and data.get("layerId") == 48:
                _body(doc, data)
            elif kind in ("VIA", "HOLE", "SLOT") or (
                    kind not in ("LAYER", "ACTIVE_LAYER", "LAYER_PHYS", "PRIMITIVE") and
                    data.get("layerId") in (1, 2, 11, 12, *range(15, 47))):
                raise ValueError("封装带额外铜、孔或开槽，不能自动转换")
    return result


def _polygon(row, geom, net):
    from .pad_polygon import from_mil

    pad, pin = row["defaultPad"], row["num"]
    ensure(set(pad) == {"padType", "path"} and row["hole"] is None
           and row["padType"] == "NORMAL" and row["plated"] is True
           and (row["specialPad"] == [] or row["specialPad"] is False)
           and type(row["layerId"]) is int and row["layerId"] == 1
           and _number(row["padAngle"]) == _number(row.get("relativeAngle", 0)) == 0
           and _um(row["padOffsetX"]) == _um(row["padOffsetY"]) == 0,
           "多边形焊盘形状、板面、孔或转角无效 " + pin)
    x, y = _number(row["centerX"]), _number(row["centerY"])
    ensure(type(geom) is list and len(geom) == 10
           and geom[:7] == [pin, "POLYGON", "NORMAL", True, x, y, 0]
           and geom[3] is True and all(type(v) in (int, float) for v in geom[4:7])
           and geom[-1] == [1] and type(geom[-1][0]) is int,
           "多边形焊盘与重开记录不一致 " + pin)
    # Native polygon vertices already use the footprint's coordinate system.
    return dict(pin=pin, net=net, **from_mil(pad["path"], [x, y], geom[7:9]))


def _pad(row, geom, net):
    pad = row["defaultPad"]
    pin, shape = row["num"], pad["padType"]
    if shape == "POLYGON":
        return _polygon(row, geom, net)
    x, y, angle = row["centerX"], row["centerY"], row["padAngle"]
    ensure(shape in ("RECT", "ELLIPSE", "OVAL") and not pad.get("radius"),
           "不支持焊盘形状 " + pin + " · " + str(shape))
    w, h = pad["width"], pad["height"]
    size = [_um(w), _um(h)]
    ensure(min(size) > 0, "焊盘尺寸无效 " + pin)
    ensure(shape != "ELLIPSE" or w == h, "不支持非圆椭圆焊盘 " + pin)
    ensure(shape != "OVAL" or size[0] != size[1], "长圆焊盘长短轴无法区分 " + pin)
    hole, drill = row["hole"], 0
    if hole is not None:
        # A top pad can retain an explicit zero-sized round hole. Only the
        # exact zero pair on layer 1 with SDK layers [1] denotes no drill.
        ensure(hole["holeType"] == "ROUND" and
               _number(hole["width"]) == _number(hole["height"]), "不支持槽孔或未知孔径 " + pin)
        drill = _um(hole["width"])
        ensure(drill > 0 or hole["width"] == 0, "孔径非正或小于坐标精度 " + pin)
    ensure(row["padType"] == "NORMAL" and row["plated"] is True and not row["specialPad"]
           and type(row["layerId"]) is int and row["layerId"] == (12 if drill else 1)
           and _number(angle) % 90 == 0,
           "不支持焊盘形状、板面或转角 " + pin)
    expected = [pin, shape, "NORMAL", True, x, y, angle, w, h,
                [1, 2, *range(15, 47)] if drill else [1]]
    ensure(geom == expected and geom[3] is True and all(type(v) is int for v in geom[-1]),
           "封装与重开焊盘几何不一致 " + pin)
    # Some editor versions store sub-micrometre rounding residues in offsets.
    ensure(_um(row["padOffsetX"]) == _um(row["padOffsetY"]) == 0, "不支持偏心焊盘 " + pin)
    return dict(pin=pin, at=[_um(x), _um(y)], net=net, size=size[::-1] if angle % 180 else size,
                shape={"RECT": "rect", "ELLIPSE": "circle", "OVAL": "oval"}[shape], drill=drill)


def _parts(job, observed, raw, constraints):
    footprints = _footprints(raw, {p["local_footprint"] for p in observed["parts"]})
    devices = list(device_attributes(raw).values())
    planned = {p["ref"]: p for p in job["parts"].values()}
    ensure(set(constraints) <= planned.keys(), "机械约束含未知位号")
    result = []
    for obs in observed["parts"]:
        ref, local, code = obs["ref"], obs["local_footprint"], obs["code"]
        part = planned[ref]
        fp = footprints[local]
        ensure(fp["source"] == obs["footprint"] == part["binding"]["footprint"]
               and fp["package"] == obs["package"] and fp["boxes"], "封装来源或本体外廓缺失 " + ref)
        matches = [d for d in devices if d.get("Supplier Part") == code and d.get("Footprint") == local]
        ensure(len(matches) == 1 and matches[0]["Manufacturer Part"] == part["binding"]["name"],
               "缺少唯一的真实制造商料号 " + ref)
        g = {item[0]: item for item in obs["geometry"]}
        ensure(len(g) == len(obs["geometry"]) == len(obs["pins"]) and
               g.keys() == fp["pads"].keys() == {str(i+1) for i in range(len(obs["pins"]))},
               "缺失或重复焊盘 " + ref)
        pads, boxes = [], list(fp["boxes"])
        for i, net in enumerate(obs["pins"], 1):
            pin = str(i)
            pad = _pad(fp["pads"][pin], g[pin], net)
            pads.append(pad)
            if pad["shape"] == "polygon":
                from .pad_polygon import bounds
                boxes.append(bounds(pad))
                continue
            x, y = pad["at"]
            rx, ry = [(v+1)//2 for v in pad["size"]]
            boxes.append([x-rx, y-ry, x+rx, y+ry])
        box = [fn(row[i] for row in boxes) for i, fn in enumerate((min, min, max, max))]
        placement = deepcopy(constraints.get(ref, {}))
        ensure(type(placement) is dict and
               placement.keys() <= {"region", "target", "fixed", "rotation", "rotations", "side"},
               "只接受区域、期望中心、固定原点、转角或板面 " + ref)
        ensure(not ("rotation" in placement and "rotations" in placement), "转角选项冲突 " + ref)
        angles = placement.get("rotations", [placement.get("rotation", 0)])
        ensure(type(angles) is list and angles and
               all(type(a) is int and a in (0, 90, 180, 270) for a in angles)
               and placement.get("side", "Top") in ("Top", "Bottom"), "转角或装配板面无效 " + ref)
        result.append(dict(ref=ref, uid=obs["uid"], code=code, mpn=matches[0]["Manufacturer Part"],
                           manufacturer=matches[0]["Manufacturer"], package=fp["package"],
                           footprint=obs["footprint"], group=str(part["group"]), box=box,
                           pads=pads, **placement))
    return result


def source(folder, profile):
    """No nets, pin maps, device assignments or manufacturing answers in the profile."""
    required = {"schema", "unit", "board", "rules", "keepouts", "placement"}
    fields(profile, required | ({"pth"} if isinstance(profile, dict) and "pth" in profile else set()))
    ensure(profile["schema"] == "copperpact.board.v1" and type(profile["placement"]) is dict,
           "需要 board.v1 板级约束")
    identity, parts = _read(folder, profile)
    spec = {k: deepcopy(profile[k]) for k in ("unit", "board", "rules", "keepouts")}
    return identity, dict(spec, parts=parts)


def geometry(folder):
    """Read verified envelopes before a board outline exists."""
    return _read(folder, {"placement": {}})


def _read(folder, profile):
    try:
        job, obs, _, sha = snapshot(folder)
        ensure(obs.get("reopened") is True and obs.get("input_sha256") == digest(job)
               and obs["project_id"] == job["project_id"], "原理图身份或重开记录不符")
        files = files_of(folder)
        raw = next(v for k, v in files.items() if k.endswith(".esch2"))
        parts = _parts(job, obs, raw, profile["placement"])
        if "pth" in profile:
            from .board_pth import derive
            revised, rows, _ = derive(raw, obs["parts"], profile["pth"], sha, profile["rules"])
            parts = _parts(job, dict(obs, parts=rows), revised, profile["placement"])
        ensure(fingerprint(folder) == sha, "读取封装期间原工程变化")
        return dict(project_id=job["project_id"], project_sha256=sha, drawing_sha256=digest(job),
                    observed_sha256=digest(obs)), parts
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration) as exc:
        raise ValueError("缺少可核对的图纸、制造商、封装或焊盘数据") from exc
