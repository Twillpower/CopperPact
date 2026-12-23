"""Opt-in board-level, upright, single-stroke pin legends. Coordinates in micrometres."""

from math import dist
import re

from .board_legend import _FONT, _gap, _geometry, _nearby
from .contract import fields, string
from .sheet import ensure


def _lines(text, left, bottom, width, step, pitch):
    for char in text:
        for stroke in _FONT[char].split():
            prev = None
            for x, y in zip(stroke[::2], stroke[1::2]):
                point = left+int(x)*step, bottom+int(y)*step
                if prev is not None:
                    yield [width, *prev, *point]
                prev = point
        left += pitch


def _requests(board, rows):
    ensure(type(rows) is list and 1 <= len(rows) <= 32, "需要 1 至 32 个引脚标识")
    lookup = {(p["ref"], p["pin"]): p["net"] for p in board["pads"]}
    result = {}
    for row in rows:
        fields(row, ("ref", "pin", "text"))
        ref, pin, text = row["ref"], row["pin"], row["text"]
        for value in (ref, pin, text):
            string(value)
        key = ref, pin
        ensure(key in lookup and key not in result, "标识焊盘不存在或重复 " + ref + "." + pin)
        net = lookup[key]
        ensure(re.fullmatch("[A-Z0-9]{1,6}", text), "标识仅支持一至六位大写字母或数字")
        if text != pin:
            ensure(net and not text.isdigit(), "标识与脚号或网络不符")
            suffix = re.split(r"[._]", net)[-1]
            ensure(text in (net, suffix) or (text == "GND" and net == "GROUND"),
                   "标识与脚号或网络不符 " + ref + "." + pin)
        ensure(not any(label["ref"] == ref and label["text"] == text for label in result.values()),
               "同一器件的引脚标识必须可区分")
        result[key] = dict(row, net=net)
    return result


def plan_marks(board, ink, keepouts):
    """Reject ambiguous associations, including a closer pin of a neighbouring component."""
    settings = ink["settings"]
    labels = _requests(board, settings["marks"])
    w, h = board["board"][2:]
    bodies, pads, obstacles = _geometry(dict(board, keepouts=keepouts), w, h, [])
    width = max(180, settings["width"])
    ensure(width <= 250, "引脚标识笔宽上限为 250 µm")
    gap = max(220, settings["gap"]+settings["mask"]+5)
    step = max(150, width)
    half = (width+1)//2
    height, pitch = 8*step, 6*step+width+gap
    for ref, box in ink["boxes"].items():
        bodies[ref] = [fn(a, b) for fn, a, b in zip((min, min, max, max), bodies[ref], box)]
        obstacles.append((box, 0))
    pins = {(ref, pin): at for ref, row in pads.items() for pin, at in row.items()}
    options = {}
    for key, label in labels.items():
        target, body = pins[key], bodies[key[0]]
        span = 6*step + 2*half + (len(label["text"])-1)*pitch
        ranked = {}
        for box in _nearby(body, span, height+2*half, target, gap, width):
            l, b, r, t = box
            if min(l, b, w-r, h-t) < gap:
                continue
            center = (l+r)/2, (b+t)/2
            distance = dist(center, target)
            if any(dist(center, at) <= distance+1 for other, at in pins.items() if other != key):
                continue
            if all(_gap(box, area) >= gap+radius for area, radius in obstacles):
                ranked[box] = distance
        ensure(ranked, "本体外无可明确归属的引脚标识位置 " + ".".join(key))
        options[key] = sorted(ranked, key=ranked.get)

    order = sorted(options, key=lambda k: (len(options[k]), k))
    placed = {}
    budget = 20000

    def solve(i):
        nonlocal budget
        if i == len(order):
            return True
        key = order[i]
        for box in options[key]:
            budget -= 1
            ensure(budget >= 0, "引脚标识位置搜索超限")
            if all(_gap(box, other) >= gap for other in placed.values()):
                placed[key] = box
                if solve(i+1):
                    return True
                del placed[key]
        return False

    ensure(solve(0), "引脚标识相互冲突")
    result = []
    for key in sorted(labels):
        label, box = labels[key], placed[key]
        paths = list(_lines(label["text"], box[0]+half, box[1]+half, width, step, pitch))
        result.append(dict(label, box=list(box), lines=paths))
    ensure(sum(len(label["lines"]) for label in result) <= 128, "引脚标识描线超过 128 段")
    return result


def strokes(ink):
    return [line for mark in (ink or {}).get("marks", []) for line in mark["lines"]]


def verify_objects(ink, objects, *, readback=None, ids=None):
    """One board polyline for each approved stroke, bound to creation IDs after reopening."""
    expected = strokes(ink)
    ensure(len(objects) == len(expected), "板级标识图元数量不符")
    if not expected:
        ensure(not ids and not readback, "存在未批准的引脚标识")
        return
    ensure(type(ids) is list and len(ids) == len(expected) and set(ids) == objects.keys()
           and all(type(uid) is str and uid for uid in ids), "板级标识身份不符")

    def matches(path, xy):
        ensure(type(path) is list and len(path) == 5 and path[2] == "L", "标识路径不符")
        values = path[:2]+path[3:]
        ensure(all(type(n) in (int, float) and abs(n) < 1000000 for n in values), "标识坐标无效")
        # The editor may reverse a straight polyline when saving its endpoints.
        return any(all((target-.05)/25.4 <= n <= (target+.05)/25.4 for n, target in zip(values, ordered))
                   for ordered in (xy, xy[2:]+xy[:2]))

    if readback is not None:
        ensure(type(readback) is list and len(readback) == len(ids) and
               {uid for uid, path in readback} == set(ids), "重开标识身份不符")
        read = dict(readback)
    for uid, (width, *xy) in zip(ids, expected):
        row = objects[uid]
        ensure(row["layerId"] == 3 and row["locked"] is False and row["netName"] == ""
               and row.get("polyType", "NORMAL") == "NORMAL" and not row.get("groupId")
               and type(row["width"]) in (int, float) and (width-.05)/25.4 <= row["width"] <= (width+.05)/25.4
               and matches(row["path"], xy),
               "存档标识板层、位置或笔宽不符")
        if readback is not None:
            ensure(matches(read[uid], xy), "重开标识位置不符")
