"""Offline, fixed-orientation top-side PCB placement in integer micrometres."""
from collections import Counter

from .contract import digest, fields, string


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _numbers(items, count):
    _require(type(items) is list and len(items) == count and
             all(type(x) is int and abs(x) <= 100_000_000 for x in items),
             "坐标和距离须为范围内的整数微米")


def _inside(a, b):
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def _rect(box, board=None):
    _numbers(box, 4)
    _require(box[0] < box[2] and box[1] < box[3], "矩形外廓无效")
    _require(board is None or _inside(box, board), "区域超出板框")


def _grow(box, d):
    l, b, r, t = box
    return l-d, b-d, r+d, t+d


def _validate(spec):
    fields(spec, "unit board edge gap grid keepouts parts".split())
    _require(spec["unit"] == "um", "需要微米坐标")
    board = spec["board"]
    _rect(board)
    edge, gap, grid = spec["edge"], spec["gap"], spec["grid"]
    _numbers([edge, gap, grid], 3)
    _require(edge >= 0 and gap > 0 and grid > 0, "板边、间隙或栅格不符")
    usable = _grow(board, -edge)
    _rect(list(usable))
    blocks = spec["keepouts"]
    _require(type(blocks) is list and len(blocks) <= 128, "禁区列表无效")
    for item in blocks:
        _rect(item, board)
    parts = spec["parts"]
    _require(type(parts) is list and 1 <= len(parts) <= 1024, "器件列表无效")
    refs = set()
    for p in parts:
        _require(type(p) is dict, "器件字段无效")
        fields(p, {"ref", "group", "box", "nets"} | ({"region", "fixed", "target"} & p.keys()))
        string(p["ref"])
        string(p["group"])
        _require(p["ref"] not in refs, "位号重复")
        refs.add(p["ref"])
        _rect(p["box"])
        if "region" in p:
            _rect(p["region"], board)
        _require(not ("target" in p and "fixed" in p), "锁定位置与布局建议冲突")
        if "target" in p:
            _numbers(p["target"], 2)
            x, y = p["target"]
            _require(_inside((x, y, x, y), board), "目标中心在板外")
        if "fixed" in p:
            _numbers(p["fixed"], 2)
        nets = p["nets"]
        _require(type(nets) is list and len(nets) <= 1024, "网络列表无效")
        for name in nets:
            string(name)
        _require(len(set(nets)) == len(nets), "器件重复列出同一网络")
    return usable


def _center(box):
    # Double coordinates to retain half micrometres on asymmetric footprints.
    a, b, c, d = box
    return a+c, b+d


def _at(p, point):
    x, y = point
    a, b, c, d = p["box"]
    return [x+a, y+b, x+c, y+d]


def _clear(box, other, gap):
    return (box[2] + gap <= other[0] or other[2] + gap <= box[0] or
            box[3] + gap <= other[1] or other[3] + gap <= box[1])


def _put(p, point, spec, usable, boxes):
    ref = p["ref"]
    _numbers(point, 2)
    if "fixed" in p:
        _require(point == p["fixed"], "固定坐标变化 " + ref)
    else:
        _require(all(v % spec["grid"] == 0 for v in point), "原点偏离栅格 " + ref)
    box = _at(p, point)
    _require(_inside(box, usable) and _inside(box, p.get("region", usable)), "超出可放区域 " + ref)
    for block in spec["keepouts"]:
        _require(_clear(box, block, spec["gap"]), "侵入禁放间隔 " + ref)
    for name, other in boxes.items():
        if not _clear(box, other, spec["gap"]):
            raise ValueError("器件间隙不足 " + name + " / " + ref)
    boxes[ref] = box


def check(spec, points):
    """Check absolute anchor coordinates independently of the free-space search."""
    usable = _validate(spec)
    fields(points, {p["ref"] for p in spec["parts"]})
    boxes, nets = {}, {}
    for p in spec["parts"]:
        ref = p["ref"]
        _put(p, points[ref], spec, usable, boxes)
        for net in p["nets"]:
            nets.setdefault(net, []).append(_center(boxes[ref]))
    length = sum(max(axis)-min(axis) for pins in nets.values() for axis in zip(*pins))
    return dict(input_sha256=digest(spec), unit="um", board=list(spec["board"]),
                points={k:list(v) for k,v in points.items()}, boxes=boxes, hpwl_um=length/2,
                status="review_required", release_allowed=False)


def _cut(free, block):
    """Retain maximal empty rectangles. Alternative cuts may overlap one another."""
    x, y, u, v = block
    keep, cuts = [], []
    for a, b, c, d in free:
        if x >= c or y >= d or u <= a or v <= b:
            keep.append((a, b, c, d))
            continue
        if a < x:
            cuts.append((a, b, x, d))
        if b < y:
            cuts.append((a, b, c, y))
        if u < c:
            cuts.append((u, b, c, d))
        if v < d:
            cuts.append((a, v, c, d))
    # Existing rectangles were mutually non-containing before this cut.
    for cut in sorted(cuts, key=_area, reverse=True):
        if not any(_inside(cut, box) for box in keep):
            keep.append(cut)
    return keep


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def _span(old, center):
    x, y = center
    if old is None:
        return x, y, x, y
    a, b, c, d = old
    return min(x, a), min(y, b), max(x, c), max(y, d)


def _median(intervals, axis):
    # Minimise a weighted sum of distances to intervals in one dimension.
    ends = sorted((box[i], weight) for box, weight in intervals for i in (axis, axis+2))
    balance = sum(weight for _, weight in intervals)
    for x, w in ends:
        balance -= w
        if balance <= 0:
            return x


def _choose(p, spec, free, fanout, groups, nets):
    region = p.get("region", spec["board"])
    grid = spec["grid"]
    a, b, c, d = p["box"]
    goal = _center(region)
    if "target" in p:
        goal = tuple(2*x for x in p["target"])
    intervals = [(goal*2, 48 if "target" in p else 2)]
    if p["group"] in groups:
        intervals.append((groups[p["group"]], 12))
    for net in p["nets"]:
        if net in nets:
            intervals.append((nets[net], max(1, 20 // (fanout[net]-1))))
    preferred = (_median(intervals, 0)-a-c, _median(intervals, 1)-b-d)

    def candidates(lo, hi, axis):
        # Grid points bracketing the unconstrained optimum, projected into this interval.
        low, high = -(-lo//grid)*grid, (hi//grid)*grid
        if low > high:
            return ()
        snap = preferred[axis] // (2*grid) * grid
        return {max(low, min(high, z)) for z in (snap, snap+grid)}

    points = set()
    for l, m, r, t in free:
        xs = candidates(max(l, region[0])-a, min(r, region[2])-c, 0)
        if xs:
            ys = candidates(max(m, region[1])-b, min(t, region[3])-d, 1)
            points.update((x, y) for x in xs for y in ys)
    _require(points, "未找到满足几何约束的位置 " + p["ref"])

    def score(point):
        x, y = _center(_at(p, point))
        cost = sum(weight * (max(0,l-x,x-r)+max(0,m-y,y-t))
                   for (l,m,r,t), weight in intervals)
        return cost, abs(x-goal[0])+abs(y-goal[1]), point

    return list(min(points, key=score))


def place(spec):
    """Return a checked layout proposal or fail without modifying the caller's data."""
    usable = _validate(spec)
    parts = spec["parts"]
    fanout = Counter(net for p in parts for net in p["nets"])
    groups, nets, points, boxes = {}, {}, {}, {}
    free = [usable]
    for block in spec["keepouts"]:
        free = _cut(free, _grow(block, spec["gap"]))

    def priority(p):
        return ("fixed" not in p, _area(p.get("region", usable)), -_area(p["box"]))

    for p in sorted(parts, key=priority):
        ref = p["ref"]
        point = p.get("fixed")
        if point is None:
            point = _choose(p, spec, free, fanout, groups, nets)
        _put(p, point, spec, usable, boxes)
        points[ref] = point
        center = _center(boxes[ref])
        group = p["group"]
        groups[group] = _span(groups.get(group), center)
        for net in p["nets"]:
            nets[net] = _span(nets.get(net), center)
        free = _cut(free, _grow(boxes[ref], spec["gap"]))
    return check(spec, points)
