"""Overlapping bottom copper strokes and continuous return-area checks, in micrometres."""

from collections import defaultdict
from dataclasses import dataclass
from math import isqrt

from .contract import fields, string


def _check(test, reason):
    if not test:
        raise ValueError(reason)


@dataclass
class _Scan:
    net: str
    width: int
    pitch: int
    vertical: bool
    right: int
    top: int
    inset: int
    blocks: list
    anchors: list
    occupied: dict
    phase: int

    def line(self, strip):
        y, l, r = strip
        xy = [y, l, y, r] if self.vertical else [l, y, r, y]
        return [self.net, 2, self.width, *xy]

    def read(self, line):
        _check(type(line) is list and len(line) == 7 and all(type(v) is int for v in line[1:])
               and line[:3] == [self.net, 2, self.width], "参考铜带网络、板层或宽度不符")
        l, y, r, t = _turn(self.vertical, line[3:])
        _check(y == t and r-l >= self.width and self.inset <= l < r <= self.right-self.inset
               and self.inset <= y <= self.top-self.inset
               and (y-self.inset-self.phase) % self.pitch == 0,
               "参考铜带方向、跨度、板边或原有走线冲突")
        return y, l, r


def _turn(vertical, box):
    x, y, u, v = box
    return (y, x, v, u) if vertical else (x, y, u, v)


def _scan(routing, rules, lines, vias):
    p = rules["plane"]
    fields(p, ("net", "pitch", "margin", "escape"))
    net = p["net"]
    string(net)
    width = rules.get("widths", {}).get(net, rules["width"])
    _check(all(type(p[k]) is int and 0 <= p[k] <= 10**7 for k in ("pitch", "margin", "escape"))
           and 0 < 5*p["pitch"] <= 4*width, "参考铜带步距、外扩或扇出距离无效")
    _check(any(n == net for _, n, *_ in routing["pads"]), "参考网络缺少焊盘")
    _check(len(lines)+len(vias)+len(routing["pads"])+len(routing["keepouts"]) <= 4000,
           "参考铜障碍规模超限")
    existing = [(x, y, u, v) for n, layer, _, x, y, u, v in lines if layer == 2 and n == net]
    prefer_vertical = (sum(abs(v-y) for x, y, u, v in existing if x == u) >
                       sum(abs(u-x) for x, y, u, v in existing if y == v))
    # Keep one additional micrometre beyond the requested distances for coordinate rounding.
    inset = routing["edge"] + (width+1)//2 + 1
    _check(all(size == width for n, side, size, *_ in lines if side == 2 and n == net),
           "参考网原有底线宽度不符")
    # A host can snap a close parallel stroke onto an existing track. Put existing
    # axes on the grid itself and add only the portions that are missing.
    for vertical in (prefer_vertical, not prefer_vertical):
        occupied = defaultdict(list)
        for l, y, r, t in (_turn(vertical, box) for box in existing):
            if y == t:
                occupied[y].append((min(l,r), max(l,r)))
        phases = {(y-inset) % p["pitch"] for y in occupied}
        if len(phases) <= 1:
            break
    else:
        raise ValueError("参考铜带步距无法对齐原有底线")
    for y, intervals in occupied.items():
        row = []
        for a, z in sorted(intervals):
            _check(a < z and (not row or row[-1][1] <= a), "参考网原有底线重叠")
            if row and row[-1][1] == a:
                row[-1] = (row[-1][0], z)
            else:
                row.append((a,z))
        occupied[y] = row
    right, top = routing["board"][::-1] if vertical else routing["board"]
    gap = routing["gap"]
    blocks, anchors = [], []

    def block(box, clearance):
        l, b, r, t = _turn(vertical, box)
        blocks.append((l-clearance, b-clearance, r+clearance, t+clearance))

    for box in routing["keepouts"]:
        block(box, gap)
    for _, name, side, x, y, *box in routing["pads"]:
        if name == net and not side:
            anchors.append((x, y, box, box))
        elif name != net and side != 1:
            block(box, max(gap, rules["mask"]+1))
    for name, x, y, diameter, drill in vias:
        radius, hole = (diameter+1)//2, (drill+1)//2
        box = [x-radius, y-radius, x+radius, y+radius]
        if name == net:
            anchors.append((x, y, box, [x-hole, y-hole, x+hole, y+hole]))
        else:
            block(box, max(gap, routing["via"][3]))
    for name, side, size, x, y, u, v in lines:
        if name != net and side == 2:
            block([min(x,u), min(y,v), max(x,u), max(y,v)], gap+(size+1)//2)
    _check(anchors, "参考网络需要同网插件孔或过孔连接底面")
    return _Scan(net, width, p["pitch"], vertical, right, top, inset, blocks, anchors,
                 dict(occupied), next(iter(phases), 0))


def _strips(scan):
    rows = range(scan.inset+scan.phase, scan.top-scan.inset+1, scan.pitch)
    _check(len(rows) <= 1000, "参考铜带行数超限")
    guard = (scan.width+1)//2 + 1
    result = []
    for y in rows:
        end = scan.right-scan.inset
        start = scan.inset
        bars = sorted((l-guard, r+guard) for l,b,r,t in scan.blocks if b-guard <= y <= t+guard)
        for a, z in bars:
            if min(a, end)-start >= scan.width:
                result.append((y, start, min(a, end)))
            start = max(start, z)
            if start >= end:
                break
        if end-start >= scan.width:
            result.append((y, start, end))
        _check(len(result) <= 4000, "参考铜带分段规模超限")
    return result


def _components(scan, strips):
    """Adjacent rows must have at least one full track width of common longitudinal span."""
    rows = defaultdict(list)
    for s in sorted(strips):
        y, l, r = s
        row = rows[y]
        _check(not row or l > row[-1][2], "参考铜带重复或重叠")
        row.append(s)
    graph = defaultdict(list)
    for y, row in rows.items():
        previous = rows.get(y-scan.pitch, [])
        i = 0
        for s in row:
            _, l, r = s
            while i < len(previous) and previous[i][2] <= l:
                i += 1
            j = i
            while j < len(previous) and previous[j][1] < r:
                other = previous[j]
                if min(r, other[2])-max(l, other[1]) >= scan.width:
                    graph[s].append(other)
                    graph[other].append(s)
                j += 1
    unseen = set(strips)
    for s in strips:
        if s not in unseen:
            continue
        pending, component = [s], []
        unseen.remove(s)
        while pending:
            v = pending.pop()
            component.append(v)
            for neighbour in graph[v]:
                if neighbour in unseen:
                    unseen.remove(neighbour)
                    pending.append(neighbour)
        yield component


def _contacts(scan, strips):
    # The strip core must cover the hole centre and extend across both sides of its ring.
    for x, y, box, _ in scan.anchors:
        a, _, b, _ = _turn(scan.vertical, box)
        axis = x if scan.vertical else y
        if any(2*abs(z-axis) < scan.width and l <= a and r >= b for z, l, r in strips):
            yield [x, y]


def propose(routing, rules, lines, vias):
    """Return additional bottom traces only. Keep the original electrical graph untouched."""
    scan = _scan(routing, rules, lines, vias)
    viable = (group for group in _components(scan, _strips(scan))
              if len(group) >= 2 and any(_contacts(scan, group)))
    best = max(viable, key=lambda group: sum(r-l for _, l, r in group), default=None)
    _check(best, "没有能可靠接地的连续参考铜面")
    _check(len(best) <= 1000, "参考铜带超过 1000 条")
    result = []
    for y, l, r in sorted(best):
        for a, z in scan.occupied.get(y, ()):
            if a >= r or z <= l:
                continue
            _check(a-l >= scan.width and r-z >= scan.width, "原有底线两侧缺少铜带延伸空间")
            result.append(scan.line((y,l,a)))
            l = z
        result.append(scan.line((y,l,r)))
    _check(len(result) <= 1000, "参考铜带超过 1000 条")
    return result


def _joined(scan, pieces):
    """Credit an original run only where both new ends meet it exactly."""
    rows = []
    starts = {(y,l) for y,l,_ in pieces}
    for y, l, r in sorted(pieces):
        start = l
        for a, z in scan.occupied.get(y, ()):
            _check(r <= a or l >= z, "铜带与原有底线重叠")
            if r == a:
                _check((y,z) in starts, "原有底线延伸断开")
            if l == z:
                _check(rows and rows[-1][0] == y and rows[-1][2] == a, "原有底线延伸断开")
                start = rows.pop()[1]
        rows.append((y,start,r))
    return rows


def _trim(path, length):
    """Consume at most the allowed path length, never rounding the allowance up."""
    while length and len(path) > 1:
        x, y = path[0]
        u, v = path[1]
        cost = isqrt((x-u)**2+(y-v)**2-1)+1
        if cost <= length:
            length -= cost
            path.pop(0)
        else:
            step = length if x == u or y == v else isqrt(length**2//2)
            path[0] = (x+step*((u>x)-(u<x)), y+step*((v>y)-(v<y)))
            break


def _protected(routing, lines, name, escape, margin):
    ends = [(side, (x, y)) for _, n, side, x, y, *_ in routing["pads"] if n == name]
    _check(len(ends) == 2 and all(side in (0, 1) for side, _ in ends), "差分回流端点不符")
    graph = defaultdict(list)
    widths = set()
    for n, layer, width, x, y, u, v in lines:
        if n == name:
            _check(layer == 1 and (x, y) != (u, v) and
                   (x == u or y == v or abs(x-u) == abs(y-v)), "差分走线须在顶层连续")
            graph[x,y].append((u,v))
            graph[u,v].append((x,y))
            widths.add(width)
    (first, a), (last, b) = ends
    _check(len(widths) == 1 and a != b and len(graph[a]) == len(graph[b]) == 1,
           "差分回流走线端点或线宽无效")
    path = [a]
    while path[-1] != b:
        next_points = [p for p in graph[path[-1]] if len(path) == 1 or p != path[-2]]
        _check(len(next_points) == 1 and len(path) < len(graph), "差分回流路径中断或分叉")
        path.append(next_points[0])
    _check(len(path) == len(graph), "差分回流路径有孤线")
    if not first:
        _trim(path, escape)
    if not last:
        path.reverse()
        _trim(path, escape)
    length = sum(isqrt((x-u)**2+(y-v)**2) for (x,y),(u,v) in zip(path, path[1:]))
    radius = (widths.pop()+1)//2 + margin
    xs, ys = zip(*path)
    return [min(xs)-radius, min(ys)-radius, max(xs)+radius, max(ys)+radius], length


def _return_area(scan, strips, box):
    # Do not count same-net drills, ordinary wires, annular rings or rounded ends as support.
    l, b, r, t = box
    for _, _, _, (a,c,d,e) in scan.anchors:
        _check(r < a or d < l or t < c or e < b, "差分回流包络经过参考网络孔位")
    l, b, r, t = _turn(scan.vertical, box)
    # Half-micrometre units keep odd widths exact. Between any two consecutive
    # rectangle edges the horizontal union is invariant, so this is not a point sample.
    rows = [(2*y-scan.width, 2*y+scan.width, x, u) for y,x,u in strips if u > l and x < r]
    events = sorted({2*b, 2*t} | {z for row in rows for z in row[:2] if 2*b < z < 2*t})
    for low, high in zip(events, events[1:]):
        cursor = l
        for x, u in sorted((x, u) for a,z,x,u in rows if a <= low and high <= z):
            if x > cursor:
                break
            cursor = max(cursor, u)
        _check(cursor >= r, "参考铜面未覆盖差分回流包络")


def verify(routing, rules, lines, vias, plane_lines, *, corridors=None):
    """Inspect actual additional traces independently of the obstacle-clipping search."""
    scan = _scan(routing, rules, lines, vias)
    _check(type(plane_lines) is list and 2 <= len(plane_lines) <= 1000, "参考铜带数量无效")
    pieces = [scan.read(line) for line in plane_lines]
    strips = _joined(scan, pieces)
    for y, x, u in strips:
        for l, b, r, t in scan.blocks:
            _check(2*max(l-u, x-r, b-y, y-t) > scan.width, "参考铜带侵入异网或禁区")
    _check(len(list(_components(scan, strips))) == 1, "参考铜带存在孤岛或搭接不足")
    contacts = list(_contacts(scan, strips))
    _check(contacts, "参考铜带未连接同网插件孔或过孔")
    covered = []
    p = rules["plane"]
    pairs = rules.get("pairs", [])
    if corridors is None:
        from . import board_pair
        corridors = board_pair.verify(routing["pads"], rules, lines, vias)
    _check(type(corridors) is list and len(corridors) == len(pairs), "差分回流缺少平行段证据")
    for pair, measured in zip(pairs, corridors):
        names = pair["nets"]
        _check(scan.net not in names and not any(n in names for n, *_ in vias),
               "差分回流参考网或换层不符")
        paths = [_protected(routing, lines, name, p["escape"], p["margin"]) for name in names]
        lengths = [length for _, length in paths]
        _check(min(lengths) >= pair["parallel"], "扇出豁免使差分回流保护长度不足")
        _check(measured["nets"] == names, "差分回流平行段网络不符")
        l, b, r, t = measured["corridor"]
        radius = (measured["width"]+1)//2+p["margin"]
        boxes = [q for q, _ in paths] + [[l-radius, b-radius, r+radius, t+radius]]
        box = [f(axis) for f, axis in zip((min, min, max, max), zip(*boxes))]
        _return_area(scan, strips, box)
        covered.append(dict(nets=list(names), box=box, lengths=lengths))
    return dict(net=scan.net, layer=2, width=scan.width, pitch=scan.pitch,
                direction="vertical" if scan.vertical else "horizontal",
                strips=len(pieces), anchors=contacts, covered=covered)
