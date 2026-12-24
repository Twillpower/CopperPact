"""Checked, in-memory changes to rows of project-local round plated through holes."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
from math import isqrt
import re

from .board_source import _pad, _um
from .contract import decode, digest, fields, string
from .footprint_patch import _documents, _replace
from .sheet import ensure


def _diagonal(x, y):
    # Upper bound, including an oblique displacement on two independent axes.
    return 1 + isqrt(x*x + y*y - 1)


def _positive(values):
    ensure(all(type(v) is int and 0 < v < 10**6 for v in values), "通孔尺寸和预算须为正整数微米")


def _targets(settings, source_sha, rules):
    from .board_process import profile
    fields(settings, ("project_sha256", "process", "tolerance", "groups"))
    ensure(settings["project_sha256"] == source_sha and type(source_sha) is str and
           re.fullmatch("[0-9a-f]{64}", source_sha),
           "通孔修订与原工程摘要不符")
    ensure(settings["process"] == "jlc-green-1oz", "通孔修订需要明确双层绿油 1 oz 条件")
    process = profile(settings["process"])
    limits = process["minimum"]
    tol = settings["tolerance"]
    fields(tol, ("minus", "plus", "position", "loss", "minimum"))
    _positive(tol.values())
    # Standard PTH only, not press-fit. Position is an engineering estimate of
    # registration, not a factory guarantee of hole-to-copper concentricity.
    ensure(tol["minus"] >= 80 and tol["plus"] >= 130 and tol["position"] >= 75 and
           tol["minimum"] >= max(limits["pth_ring"], (rules["bridge"] or {}).get("ring", 0)),
           "通孔公差或孔环要求低于工艺预算")
    mask = rules["mask"]
    ensure(type(mask) is int and 0 <= mask < 10**6, "通孔开窗预算不符")
    groups = settings["groups"]
    ensure(type(groups) is list and 0 < len(groups) <= 64, "需要通孔修订组")
    result = {}
    for group in groups:
        fields(group, ("ref", "footprint", "pins", "pitch", "old_drill", "old_land",
                       "drill", "land", "lead", "drawing"))
        ref, pins = group["ref"], group["pins"]
        string(ref, 64)
        string(group["footprint"], 128)
        string(group["drawing"])
        ensure(type(pins) is list and 2 <= len(pins) <= 128 and
               all(type(pin) is str and re.fullmatch("[1-9][0-9]{0,4}", pin) for pin in pins),
               "需要按直线顺序列出通孔脚号")
        lead = group["lead"]
        ensure(type(lead) is list and len(lead) == 2, "需要矩形引脚标称截面")
        drill, land, pitch = group["drill"], group["land"], group["pitch"]
        old_drill, old_land = group["old_drill"], group["old_land"]
        _positive([drill, land, pitch, old_drill, old_land, *lead])
        ensure(old_land > old_drill and (drill, land) != (old_drill, old_land), "原孔盘无效或无变化")
        lower, upper = drill - tol["minus"], drill + tol["plus"]
        offset = _diagonal(tol["position"], tol["position"])
        remaining = (land - upper)//2 - offset - tol["loss"]
        ensure(remaining >= tol["minimum"], "计入最大成品孔、孔位与铜损后单边孔环不足 " + ref)
        clearance = lower - _diagonal(*lead)
        ensure(limits["drill"] <= drill <= process["max_drill"] and clearance > 0,
               "孔径超出范围或最小孔无法容纳标称引脚 " + ref)
        ensure(pitch - upper - 2*offset >= limits["pth_gap"] and
               pitch - land - 2*mask >= limits["mask_web"], "孔边距或阻焊桥不足 " + ref)
        for pin in pins:
            ensure((ref, pin) not in result, "通孔修订脚号重复")
            result[ref, pin] = dict(ref=ref, pin=pin, footprint=group["footprint"],
                                    old_drill=old_drill, old_land=old_land, drill=drill, land=land,
                                    mask=land + 2*mask, ring=(land-drill)//2, remaining=remaining,
                                    minimum=tol["minimum"], lower=lower, upper=upper,
                                    offset=offset, loss=tol["loss"], nominal_lead_clearance=clearance)
    return result


def _pitch(settings, centers):
    for group in settings["groups"]:
        points = [centers[group["ref"], pin] for pin in group["pins"]]
        steps = {(u-x, v-y) for (x, y), (u, v) in zip(points, points[1:])}
        ensure(len(steps) == 1 and sorted(map(abs, next(iter(steps)))) == [0, group["pitch"]],
               "原生通孔中心距或脚序与图纸不符 " + group["ref"])


def _edits(change):
    drill, land = (round(change[k]/25.4, 6) for k in ("drill", "land"))
    expansion = round((change["mask"]-change["land"])/2/25.4, 6)
    return dict(hole=dict(holeType="ROUND", width=drill, height=drill),
                defaultPad=dict(padType="ELLIPSE", width=land, height=land),
                topSolderExpansion=expansion, bottomSolderExpansion=expansion)


def _unlocked(records, footprint):
    meta = [b for _, h, b in records if h["type"] == "META"]
    ensure(len(meta) == 1 and meta[0]["source"].split("|")[0] == footprint and
           all(b.get("locked", False) is False for _, h, b in records
               if h["type"] in ("DOCHEAD", "META") or
               (h["type"] == "LAYER" and b.get("layerId") in (1, 2, 7, 8, 12))),
           "项目内封装来源变化或已锁定")
    pads = [(b["num"], (i, b)) for i, h, b in records if h["type"] == "PAD"]
    ensure(len(pads) == len(dict(pads)), "原生通孔脚号重复")
    return dict(pads)


def derive(raw, observed, settings, source_sha, rules):
    """Return a separate candidate sheet, expected SDK geometry and bound proposal."""
    targets = _targets(settings, source_sha, rules)
    rows = deepcopy(observed)
    owners = Counter(p["local_footprint"] for p in rows)
    parts = {p["ref"]: p for p in rows}
    ensure(len(parts) == len(rows) and all(ref in parts for ref, _ in targets), "通孔位号缺失或重复")
    used = {parts[ref]["local_footprint"] for ref, _ in targets}
    ensure(all(owners[k] == 1 for k in used), "拒绝修改共享封装模板")
    lines, docs = _documents(raw, used)
    centers, pads = {}, {}
    for (ref, pin), change in targets.items():
        part = parts[ref]
        uid = part["local_footprint"]
        ensure(part["footprint"] == change["footprint"], "通孔封装身份不符 " + ref)
        if uid not in pads:
            pads[uid] = _unlocked(docs[uid], change["footprint"])
        geometries = [g for g in part["geometry"] if g[0] == pin]
        ensure(pin in pads[uid] and len(geometries) == 1, "原生通孔或重开记录缺失或重复")
        index, body = pads[uid][pin]
        geom = geometries[0]
        old = _pad(body, geom, None)
        ensure(old["shape"] == "circle" and old["drill"] == change["old_drill"] and
               old["size"] == [change["old_land"]]*2, "通孔原孔径或铜盘尺寸不符 " + ref + "." + pin)
        fields(body["hole"], ("holeType", "width", "height"))
        fields(body["defaultPad"], ("padType", "width", "height"))
        ensure(body.get("locked") is False and body.get("groupId", 0) in (0, "") and
               (body.get("specialPad") == [] or body.get("specialPad") is False) and
               body.get("padLen", 0) == 0 and body.get("relativeAngle", 0) == 0 and
               not body.get("netName") and not body.get("refs") and not body.get("networkList") and
               body["padOffsetX"] == body["padOffsetY"] == 0 and
               all(body[k] is None for k in ("topSolderExpansion", "bottomSolderExpansion",
                                              "topPasteExpansion", "bottomPasteExpansion")),
               "通孔已锁定、偏心、存在关联或已有自定义开窗")
        edits = _edits(change)
        lines[index] = _replace(lines[index], edits)
        actual = decode(lines[index].partition("||")[2].rstrip().removesuffix("|"))
        ensure(digest(actual) == digest(dict(body, **edits)), "通孔修订存在范围外变化")
        geom[7:9] = [edits["defaultPad"]["width"]]*2
        new = _pad(actual, geom, None)
        ensure(new["at"] == old["at"] and new["drill"] == change["drill"] and
               new["size"] == [change["land"]]*2 and _um(actual["topSolderExpansion"]) == rules["mask"],
               "通孔修订几何回读不符")
        centers[ref, pin] = old["at"]
    _pitch(settings, centers)
    revised = "\n".join(lines).encode("utf8")
    return revised, rows, dict(settings=deepcopy(settings), changes=list(targets.values()),
                               before_sha256=sha256(raw).hexdigest(), after_sha256=sha256(revised).hexdigest())


def original(board, plan):
    """Compare the original sheet against the same candidate with just the old dimensions."""
    pads = {(p["ref"], p["pin"]): p for p in deepcopy(board["pads"])}
    ensure(len(pads) == len(board["pads"]), "修订候选焊盘重复")
    for row in plan["changes"]:
        p = pads[row["ref"], row["pin"]]
        ensure(p["shape"] == "circle" and p["drill"] == row["drill"] and p["size"] == [row["land"]]*2,
               "规划孔盘与修订不符")
        p.update(drill=row["old_drill"], size=[row["old_land"]]*2)
    return dict(board, pads=list(pads.values()))


def check_archive(settings, source_sha, board, ink, sheet):
    plan = ink["pth"]
    targets = _targets(settings, source_sha, board["rules"])
    ensure(digest(plan["settings"]) == digest(settings) and
           digest(plan["changes"]) == digest(list(targets.values())) and
           plan["after_sha256"] == ink["before_sha256"], "通孔修订记录或派生次序不符")
    original(board, plan)
    refs = {p["ref"]: p["footprint"] for p in ink["bindings"]}
    _, docs = _documents(sheet, {refs[ref] for ref, _ in targets})
    centers, indexed = {}, {}
    for key, change in targets.items():
        ref, pin = key
        if ref not in indexed:
            ensure(list(refs.values()).count(refs[ref]) == 1, "归档含共享通孔模板")
            indexed[ref] = _unlocked(docs[refs[ref]], change["footprint"])
        _, body = indexed[ref][pin]
        ensure(all(body[k] == v for k, v in _edits(change).items()), "归档孔、铜盘或开窗尺寸不符")
        centers[key] = [_um(body["centerX"]), _um(body["centerY"])]
    _pitch(settings, centers)
