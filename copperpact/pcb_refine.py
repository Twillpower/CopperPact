"""Offline top-side placement edits scored by priority pad pairs."""
from collections import defaultdict

from .contract import digest, fields, string
from .pcb_place import (_at, _cut, _grow, _median, _numbers, _require, check)


def _box(item, angle):
    a, b, c, d = item["box"]
    return [-c, -d, -a, -b] if angle else [a, b, c, d]


def _prepare(spec, points, request):
    check(spec, points)
    fields(request, ("pads", "moves", "links"))
    items = {p["ref"]:p for p in spec["parts"]}
    pads, moves, links = request["pads"], request["moves"], request["links"]
    fields(pads, items)
    offsets, nets, allowed = {}, {}, {}
    for ref, item in items.items():
        rows = pads[ref]
        _require(type(rows) is list and len(rows) <= 4096, "焊盘列表无效")
        a, b, c, d = item["box"]
        seen = set()
        for row in rows:
            _require(type(row) is list and len(row) == 4, "焊盘格式无效")
            number, net, x, y = row
            string(number)
            key = (ref, number)
            _numbers([x, y], 2)
            _require(key not in offsets and a <= x <= c and b <= y <= d, "重复焊盘或中心超出外廓")
            offsets[key] = (x, y)
            if net is not None:
                string(net)
                nets[key] = net
                seen.add(net)
        _require(seen == set(item["nets"]), "焊盘网络不符 " + ref)

    _require(type(moves) is list and 1 <= len(moves) <= len(items), "活动对象列表无效")
    for move in moves:
        fields(move, ("ref", "angles", "travel_um"))
        ref, angles, travel = move["ref"], move["angles"], move["travel_um"]
        string(ref)
        _require(ref in items and ref not in allowed and "fixed" not in items[ref],
                 "未知、锁定或重复活动位号 " + ref)
        _numbers([travel], 1)
        _require(travel >= 0 and type(angles) is list and
                 all(type(a) is int and a in (0, 180) for a in angles) and
                 0 in angles and len(set(angles)) == len(angles), "位移或转角范围无效")
        allowed[ref] = move

    _require(type(links) is list and 1 <= len(links) <= 8192, "连接列表无效")
    pairs = set()
    for link in links:
        _require(type(link) is list and len(link) == 5, "连接格式无效")
        r, i, s, j, weight = link
        for field in link[:4]:
            string(field)
        _require(type(weight) is int and 1 <= weight <= 1_000_000, "优先级须为正整数")
        ends = frozenset(((r, i), (s, j)))
        _require(r != s and (r, i) in nets and nets[r, i] == nets.get((s, j)) and
                 ends not in pairs, "焊盘对重复、缺失或不同网")
        pairs.add(ends)
    return items, offsets, allowed


def _pin(points, angles, offsets, ref, pin):
    x, y = points[ref]
    dx, dy = offsets[ref, pin]
    return (x-dx, y-dy) if angles[ref] else (x+dx, y+dy)


def _distances(links, points, angles, offsets):
    values = []
    for r, i, s, j, weight in links:
        x, y = _pin(points, angles, offsets, r, i)
        u, v = _pin(points, angles, offsets, s, j)
        values.append(abs(x-u) + abs(y-v))
    return dict(lengths_um=values, weighted_um=sum(v*link[4] for v, link in zip(values, links)))


def verify(spec, points, request, observed, rotations):
    """Rebuild the oriented envelopes without relying on the search results."""
    items, offsets, allowed = _prepare(spec, points, request)
    fields(observed, items)
    fields(rotations, items)
    changed, parts = [], []
    for ref, item in items.items():
        point, angle = observed[ref], rotations[ref]
        _numbers(point, 2)
        _require(type(angle) is int and angle in (0, 180), "旋转无效")
        if point != points[ref] or angle:
            move = allowed.get(ref)
            _require(move and angle in move["angles"] and
                     all(abs(a-b) <= move["travel_um"] for a,b in zip(point,points[ref])),
                     "未授权的位移或旋转 " + ref)
            changed.append(ref)
        parts.append(dict(item, box=_box(item, angle)))
    result = check(dict(spec, parts=parts), observed)
    links = request["links"]
    before = _distances(links, points, dict.fromkeys(items, 0), offsets)
    after = _distances(links, observed, rotations, offsets)
    _require(after["weighted_um"] <= before["weighted_um"], "优先连接总距离增加")
    stamp = digest(dict(spec=spec, points=points, request=request))
    return dict(result, input_sha256=stamp, rotations=dict(rotations), changed=changed,
                before=before, after=after)


def _available(spec, part, origin, travel, angle, boxes):
    # Clip the search to the reachable envelope before subtracting obstacles.
    x, y = origin
    a, b, c, d = _box(part, angle)
    region = part.get("region", spec["board"])
    l, m, r, t = _grow(spec["board"], -spec["edge"])
    l, m = max(l, region[0], x+a-travel), max(m, region[1], y+b-travel)
    r, t = min(r, region[2], x+c+travel), min(t, region[3], y+d+travel)
    if r-l < c-a or t-m < d-b:
        return
    free = [(l, m, r, t)]
    for block in boxes:
        u, v, w, z = _grow(block, spec["gap"])
        if u < r and v < t and w > l and z > m:
            free = _cut(free, (u, v, w, z))
    for l, m, r, t in free:
        if r-l >= c-a and t-m >= d-b:
            yield l-a, m-b, r-c, t-d


def _snap(lo, hi, grid, target):
    a, b = -(-lo//grid)*grid, (hi//grid)*grid
    if a > b:
        return ()
    low = target//grid*grid
    return {max(a, min(b, z)) for z in (low, low+grid)}


def _edit(spec, ref, part, move, origin, points, angles, offsets, neighbours, blocks):
    x, y = points[ref]
    best = None
    for angle in move["angles"]:
        # Translate each remote pad into the preferred local footprint origin.
        goals = []
        sign = -1 if angle else 1
        for pin, other, remote, weight in neighbours:
            u, v = _pin(points, angles, offsets, other, remote)
            dx, dy = offsets[ref, pin]
            goals.append(((u-sign*dx, v-sign*dy)*2, weight))
        tx, ty = (_median(goals, axis) for axis in (0, 1))
        for l, b, r, t in _available(spec, part, origin, move["travel_um"], angle, blocks):
            for i in _snap(l, r, spec["grid"], tx):
                for j in _snap(b, t, spec["grid"], ty):
                    score = sum((abs(i-u)+abs(j-v))*w for (u,v,_,_),w in goals)
                    key = (score, abs(x-i)+abs(y-j), angle != angles[ref], angle, i, j)
                    if best is None or key < best:
                        best = key
        if angle == angles[ref]:
            current = sum((abs(x-u)+abs(y-v))*w for (u,v,_,_),w in goals)
    if best is not None and best[0] < current:
        angles[ref] = best[3]
        points[ref] = list(best[4:])
        return True
    return False


def refine(spec, points, request):
    """Only improve the weighted objective on an explicit, bounded active set."""
    items, offsets, allowed = _prepare(spec, points, request)
    adjacency = defaultdict(list)
    for r, i, s, j, weight in request["links"]:
        adjacency[r].append((i, s, j, weight))
        adjacency[s].append((j, r, i, weight))
    trial, angles = dict(points), dict.fromkeys(items, 0)
    boxes = {r:_at(p, points[r]) for r,p in items.items()}
    for _ in range(4):
        improved = False
        for ref, move in allowed.items():
            if not adjacency[ref]:
                continue
            blocks = spec["keepouts"] + [box for k,box in boxes.items() if k != ref]
            p = items[ref]
            if _edit(spec, ref, p, move, points[ref], trial, angles, offsets, adjacency[ref], blocks):
                boxes[ref] = _at(dict(p, box=_box(p, angles[ref])), trial[ref])
                improved = True
        if not improved:
            break
    return verify(spec, points, request, trial, angles)
