"""Checked, in-memory changes to plated round holes and associated mask openings."""

from collections import Counter
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from math import isqrt
import re

from .board_source import _pad, _um
from . import board_windows
from .contract import decode, digest, fields, string
from .footprint_patch import _documents, _replace
from .sheet import ensure


def _diagonal(x, y):
    # Upper bound, including an oblique displacement on two independent axes.
    return 1 + isqrt(x*x + y*y - 1)


def _positive(values):
    ensure(all(type(v) is int and 0 < v < 10**6 for v in values), "通孔尺寸和预算须为正整数微米")


def _pins(group):
    ref, pins = group["ref"], group["pins"]
    string(ref, 64)
    string(group["footprint"], 128)
    ensure(type(pins) is list and 1 <= len(pins) <= 128 and
           all(type(pin) is str and re.fullmatch("[1-9][0-9]{0,4}", pin) for pin in pins) and
           len(pins) == len(set(pins)), "焊盘脚号缺失或重复")
    return ref, pins


def _source_limits(source, lead, pins, lower):
    fields(source, ("square_pins", "solder_nm", "paste_nm", "max_lead", "span_tolerance"))
    square, maximum = source["square_pins"], source["max_lead"]
    ensure(type(square) is list and all(p in pins for p in square) and
           len(square) == len(set(square)), "方盘脚号无效")
    ensure(type(maximum) is list and len(maximum) == 2 and
           all(type(n) is int and 0 <= n <= 10**6 for n in
               (source["solder_nm"], source["paste_nm"])), "原开窗或最大引脚资料不完整")
    _positive([*maximum, source["span_tolerance"]])
    ensure(all(m >= n for m, n in zip(maximum, lead)), "最大引脚小于标称值")
    # This is a necessary screening condition only. Drill displacement,
    # lead tilt and simultaneous insertion are still independent open items.
    slack = lower - _diagonal(*maximum) - source["span_tolerance"]
    ensure(slack > 0, "最小孔无法覆盖最大引脚和跨距公差")
    return slack


def _targets(settings, source_sha, rules):
    from .board_process import profile
    ensure(type(settings) is dict, "通孔修订需要对象")
    fields(settings, {"project_sha256", "process", "tolerance", "groups"} |
           (settings.keys() & {"masks", "rect_windows"}))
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
        ensure(type(group) is dict, "通孔修订组无效")
        fields(group, {"ref", "footprint", "pins", "pitch", "old_drill", "old_land",
                       "drill", "land", "lead", "drawing"} | (group.keys() & {"source"}))
        ref, pins = _pins(group)
        string(group["drawing"])
        ensure(len(pins) >= 2, "需要按直线顺序列出通孔脚号")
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
        if "source" in group:
            slack = _source_limits(group["source"], lead, pins, lower)
        for pin in pins:
            ensure((ref, pin) not in result, "通孔修订脚号重复")
            result[ref, pin] = dict(ref=ref, pin=pin, footprint=group["footprint"],
                                    old_drill=old_drill, old_land=old_land, drill=drill, land=land,
                                    mask=land + 2*mask, ring=(land-drill)//2, remaining=remaining,
                                    minimum=tol["minimum"], lower=lower, upper=upper,
                                    offset=offset, loss=tol["loss"], nominal_lead_clearance=clearance)
            if "source" in group:
                source = group["source"]
                result[ref, pin].update(shape="rect" if pin in source["square_pins"] else "circle",
                                        solder_nm=source["solder_nm"], paste_nm=source["paste_nm"],
                                        span_clearance=slack)
    return result


def _mask_targets(settings, targets):
    masks = {}
    if "masks" in settings:
        groups = settings["masks"]
        ensure(type(groups) is list and 0 < len(groups) <= 64, "需要贴片开窗明细")
        for group in groups:
            fields(group, ("ref", "footprint", "pins"))
            ref, pins = _pins(group)
            for pin in pins:
                key = ref, pin
                ensure(key not in targets and key not in masks, "开窗修订脚号重复")
                masks[key] = group["footprint"]
    return masks


def _mask_rows(masks, rules):
    return [dict(ref=ref, pin=pin, expansion=rules["mask"]) for ref, pin in masks]


def _pitch(settings, centers):
    for group in settings["groups"]:
        points = [centers[group["ref"], pin] for pin in group["pins"]]
        steps = {(u-x, v-y) for (x, y), (u, v) in zip(points, points[1:])}
        ensure(len(steps) == 1 and sorted(map(abs, next(iter(steps)))) == [0, group["pitch"]],
               "原生通孔中心距或脚序与图纸不符 " + group["ref"])


def _edits(change):
    drill, land = (round(change[k]/25.4, 6) for k in ("drill", "land"))
    expansion = round((change["mask"]-change["land"])/2/25.4, 6)
    pad = dict(padType="ELLIPSE", width=land, height=land)
    if change.get("shape") == "rect":
        pad.update(padType="RECT", radius=0)
    return dict(hole=dict(holeType="ROUND", width=drill, height=drill), defaultPad=pad,
                topSolderExpansion=expansion, bottomSolderExpansion=expansion)


def _check_expansions(body, change, *, paste_only=False):
    for face in ("top", "bottom"):
        for kind in (("Paste",) if paste_only else ("Solder", "Paste")):
            actual = body[face + kind + "Expansion"]
            expected = change.get(kind.lower()+"_nm")
            if expected is None:
                ensure(actual is None, "焊盘已有自定义开窗")
            else:
                ensure(type(actual) in (int, float) and Decimal(str(actual))*25400 == expected,
                       "原生阻焊或锡膏外扩与声明不符")


def _square(body):
    pad = body["defaultPad"]
    ensure(type(pad.get("radius")) in (float, int) and pad["radius"] == 0, "方盘圆角字段无效")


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
    masks = _mask_targets(settings, targets)
    selected = board_windows.requests(settings, targets, masks)
    footprints = {key: value["footprint"] for key, value in targets.items()} | masks
    rows = deepcopy(observed)
    owners = Counter(p["local_footprint"] for p in rows)
    parts = {p["ref"]: p for p in rows}
    ensure(len(parts) == len(rows) and all(ref in parts for ref, _ in footprints), "焊盘位号缺失或重复")
    used = {parts[ref]["local_footprint"] for ref, _ in footprints}
    ensure(all(owners[k] == 1 for k in used), "拒绝修改共享封装模板")
    lines, docs = _documents(raw, used)
    centers, pads = {}, {}
    for (ref, pin), footprint in footprints.items():
        change = targets.get((ref, pin))
        part = parts[ref]
        uid = part["local_footprint"]
        ensure(part["footprint"] == footprint, "焊盘封装身份不符 " + ref)
        if uid not in pads:
            pads[uid] = _unlocked(docs[uid], footprint)
        geometries = [g for g in part["geometry"] if g[0] == pin]
        ensure(pin in pads[uid] and len(geometries) == 1, "原生通孔或重开记录缺失或重复")
        index, body = pads[uid][pin]
        geom = geometries[0]
        old = _pad(body, geom, None)
        ensure(body.get("locked") is False and body.get("groupId", 0) in (0, "") and
               (body.get("specialPad") == [] or body.get("specialPad") is False) and
               body.get("padLen", 0) == 0 and not body.get("netName") and
               not body.get("refs") and not body.get("networkList"), "焊盘已锁定或存在关联")
        _check_expansions(body, change or {})
        if change:
            shape = change.get("shape", "circle")
            ensure(old["shape"] == shape and old["drill"] == change["old_drill"] and
                   old["size"] == [change["old_land"]]*2 and body.get("relativeAngle", 0) == 0 and
                   body["padOffsetX"] == body["padOffsetY"] == 0,
                   "原孔径、铜盘尺寸、形状或偏心不符 " + ref + "." + pin)
            fields(body["hole"], ("holeType", "width", "height"))
            fields(body["defaultPad"], {"padType", "width", "height"} | ({"radius"} if shape == "rect" else set()))
            if shape == "rect":
                _square(body)
            edits = _edits(change)
        else:
            ensure(body["hole"] is None and old["shape"] == "rect" and body["layerId"] == 1,
                   "仅支持顶面矩形贴片阻焊修订")
            edits = dict(topSolderExpansion=round(rules["mask"]/25.4, 6))
        lines[index] = _replace(lines[index], edits)
        actual = decode(lines[index].partition("||")[2].rstrip().removesuffix("|"))
        ensure(digest(actual) == digest(dict(body, **edits)), "通孔修订存在范围外变化")
        if not change:
            ensure(_pad(actual, geom, None) == old and _um(actual["topSolderExpansion"]) == rules["mask"],
                   "贴片开窗修订改变原焊盘或外扩不符")
            continue
        geom[7:9] = [edits["defaultPad"]["width"]]*2
        new = _pad(actual, geom, None)
        ensure(new["at"] == old["at"] and new["shape"] == old["shape"] and new["drill"] == change["drill"] and
               new["size"] == [change["land"]]*2 and _um(actual["topSolderExpansion"]) == rules["mask"],
               "通孔修订几何回读不符")
        centers[ref, pin] = old["at"]
    _pitch(settings, centers)
    revised = "\n".join(lines).encode("utf8")
    if selected:
        refs = {ref: p["local_footprint"] for ref, p in parts.items()}
        revised = board_windows.windows(revised, refs, selected, rules["mask"])
    plan = dict(settings=deepcopy(settings), changes=list(targets.values()),
                before_sha256=sha256(raw).hexdigest(), after_sha256=sha256(revised).hexdigest())
    if selected:
        plan["rect_windows"] = deepcopy(settings["rect_windows"])
    if masks:
        plan["masks"] = _mask_rows(masks, rules)
    return revised, rows, plan


def original(board, plan):
    """Compare the original sheet against the same candidate with just the old dimensions."""
    pads = {(p["ref"], p["pin"]): p for p in deepcopy(board["pads"])}
    ensure(len(pads) == len(board["pads"]), "修订候选焊盘重复")
    for row in plan["changes"]:
        p = pads[row["ref"], row["pin"]]
        ensure(p["shape"] == row.get("shape", "circle") and p["drill"] == row["drill"] and
               p["size"] == [row["land"]]*2,
               "规划孔盘与修订不符")
        p.update(drill=row["old_drill"], size=[row["old_land"]]*2)
    return dict(board, pads=list(pads.values()))


def check_archive(settings, source_sha, board, ink, sheet):
    plan = ink["pth"]
    targets = _targets(settings, source_sha, board["rules"])
    masks = _mask_targets(settings, targets)
    selected = board_windows.requests(settings, targets, masks)
    ensure(digest(plan["settings"]) == digest(settings) and
           ("rect_windows" in plan) == bool(selected) and
           digest(plan.get("rect_windows")) == digest(settings.get("rect_windows")) and
           ("masks" in plan) == bool(masks) and
           digest(plan.get("masks", [])) == digest(_mask_rows(masks, board["rules"])) and
           digest(plan["changes"]) == digest(list(targets.values())) and
           plan["after_sha256"] == ink["before_sha256"], "通孔修订记录或派生次序不符")
    original(board, plan)
    refs = {p["ref"]: p["footprint"] for p in ink["bindings"]}
    board_windows.windows(sheet, refs, selected, board["rules"]["mask"], check=True)
    footprints = {key: value["footprint"] for key, value in targets.items()} | masks
    _, docs = _documents(sheet, {refs[ref] for ref, _ in footprints})
    centers, indexed = {}, {}
    for key, footprint in footprints.items():
        ref, pin = key
        if ref not in indexed:
            ensure(list(refs.values()).count(refs[ref]) == 1, "归档含共享通孔模板")
            indexed[ref] = _unlocked(docs[refs[ref]], footprint)
        _, body = indexed[ref][pin]
        if key in masks:
            expansion = (board_windows.suppress(body)["topSolderExpansion"] if key in selected else
                         round(board["rules"]["mask"]/25.4, 6))
            ensure(body["layerId"] == 1 and body["hole"] is None and body["defaultPad"]["padType"] == "RECT"
                   and body["topSolderExpansion"] == expansion
                   and body["bottomSolderExpansion"] is body["topPasteExpansion"] is
                   body["bottomPasteExpansion"] is None, "归档贴片开窗不符")
            continue
        change = targets[key]
        if change.get("shape") == "rect":
            _square(body)
        _check_expansions(body, change, paste_only=True)
        expected = _edits(change)
        if key in selected:
            expected.update(board_windows.suppress(body))
        ensure(all(body[k] == v for k, v in expected.items()), "归档孔、铜盘或开窗尺寸不符")
        centers[key] = [_um(body["centerX"]), _um(body["centerY"])]
    _pitch(settings, centers)
