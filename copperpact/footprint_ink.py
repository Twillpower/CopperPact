"""Conservative local placement of native top legend paths, in memory only."""

from copy import deepcopy
from dataclasses import dataclass
from math import ceil, cos, floor, hypot, radians, sin, sqrt, tan

from .board_silk import _simple


def _check(value, message):
    if not value:
        raise ValueError(message)


def _number(v):
    _check(type(v) in (int, float) and abs(v) <= 100000, "无效的封装丝印坐标或尺寸")
    return v


def _box(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _grow(box, d):
    l, b, r, t = box
    return l-d, b-d, r+d, t+d


def _gap(a, b):
    return hypot(max(0, a[0]-b[2], b[0]-a[2]), max(0, a[1]-b[3], b[1]-a[3]))


def _arc(a, b, sweep):
    """Bound the arc by chords with a circumscribed error disk, in micrometres."""
    _check(.01 <= abs(_number(sweep)) < 360, "封装丝印圆弧角度错误")
    angle = radians(sweep)
    dx, dy = b[0]-a[0], b[1]-a[1]
    offset = .5/tan(angle/2)
    cx, cy = (a[0]+b[0])/2-dy*offset, (a[1]+b[1])/2+dx*offset
    x, y = a[0]-cx, a[1]-cy
    radius = hypot(x, y)
    # Radius * theta² / 8 bounds chord sagitta. Keep it below a quarter micron.
    count = max(2, ceil(abs(angle)*sqrt(radius/2)))
    _check(count <= 512, "封装丝印圆弧超出范围")
    step = angle/count
    vertices = [(cx+x*cos(i*step)-y*sin(i*step), cy+x*sin(i*step)+y*cos(i*step))
                for i in range(1, count)]
    return [*vertices, b], radius*step*step/8


@dataclass
class _Ink:
    # Each cell encloses a centreline chord. Radius includes stroke and arc error.
    cells: list
    bounds: tuple
    edges: list
    fill: bool
    circle: bool

    def clears(self, windows, gap):
        return all(_gap(box, pad) >= r+gap for box, r in self.cells for pad in windows)

    def touches(self, other):
        return _gap(self.bounds, other.bounds) == 0 and any(
            _gap(a, b) <= r+s for a, r in self.cells for b, s in other.cells)


def _circle_arcs(path):
    """Expose both signed half-arcs to the same clearance checks as any other path."""
    if path[:1] != ["CIRCLE"]:
        return path
    _check(len(path) == 4, "封装丝印圆形参数无效")
    x, y, r = map(_number, path[1:])
    _check(r > 0, "封装丝印圆形半径无效")
    return [x+r, y, "ARC", 180, x-r, y, "ARC", 180, x+r, y]


def _read(kind, body, *, verify=True):
    fill = kind == "FILL"
    width = _number(body.get("width"))
    _check(width >= 0 if fill else width > 0, "封装丝印线宽无效")
    path = body.get("path")
    _check(type(path) is list, "封装丝印路径缺失")
    if fill:
        _check(body.get("fillStyle", "SOLID") == "SOLID" and len(path) == 1,
               "仅支持单轮廓实心丝印")
        path = path[0]
    else:
        _check(body.get("polyType", "NORMAL") == "NORMAL", "封装丝印类型不支持")
        path = _circle_arcs(path)
    _check(type(path) is list and 5 <= len(path) <= 512, "封装丝印路径无效")

    def point(i):
        _check(i+1 < len(path), "封装丝印路径截断")
        return _number(path[i])*25.4, _number(path[i+1])*25.4

    pen = width*12.7
    points, edges, cells = [point(0)], [], []
    i, last = 2, 0
    while i < len(path):
        arc = path[i] == "ARC"
        if arc or path[i] == "L":
            i += 2 if arc else 1
        else:
            _check(edges and not edges[-1][2], "封装丝印路径指令不支持")
        a, b = points[-1], point(i)
        _check(a != b, "封装丝印线段退化")
        vertices, guard = _arc(a, b, path[i-1]) if arc else ([b], 0)
        edges.append((last, i, arc))
        for v in vertices:
            cells.append((_box([points[-1], v]), pen+guard))
            points.append(v)
        _check(len(cells) <= 1024, "封装丝印路径过长")
        last, i = i, i+2
    bounds = _box([p for box, r in cells for p in (_grow(box, r)[:2], _grow(box, r)[2:])])
    if fill:
        if verify:
            _simple(points)
        # A solid can contain a pad without crossing its boundary.
        cells = [(bounds, 0)]
    circle = (not fill and len(edges) == 2 and all(arc for _, _, arc in edges)
              and points[0] == points[-1] and path[3] == path[7] and abs(path[3]) == 180)
    if circle:
        # Endpoint subtraction can add a few ulps to an exactly closed centre.
        # Require an opening larger than the coordinate rounding in _move.
        diameter = hypot(path[4]-path[0], path[5]-path[1])
        _check(diameter-width > 1e-9, "封装丝印圆形无中心间隙")
    return _Ink(cells, bounds, edges, fill, circle)


def _center(box):
    return (box[0]+box[2])/2, (box[1]+box[3])/2


def _nearest(box, windows):
    x, y = _center(box)
    distances = [_gap((x, y, x, y), w) for w in windows]
    best = min(distances)
    return {i for i, d in enumerate(distances) if d-best <= 1e-7}


def _same_mark(before, after, windows):
    owners = _nearest(before, windows)
    if len(owners) != 1 or owners != _nearest(after, windows):
        return False
    owner, = owners
    x, y = _center(windows[owner])
    a, b = _center(before)
    u, v = _center(after)
    # A displaced mark may not jump across the pad or reverse its facing.
    return (a-x)*(u-x)+(b-y)*(v-y) > 0


def _anchors(indices, items, original, center):
    """Keep opposite ends of an inset arc fixed along the axis it straddles."""
    fixed = [1, 1]
    for i in indices:
        source = items[i][2]["path"]
        for a, b, arc in original[i].edges:
            if arc:
                for axis in (0, 1):
                    u, v = (source[j+axis]*25.4-center[axis] for j in (a, b))
                    if u*v <= 0:
                        fixed[axis] = max(fixed[axis], abs(u)+1, abs(v)+1)
    return fixed


def _move(body, ink, center, shift, rigid, target, fixed):
    """An arc moves rigidly. Only straight spans can bridge two shifted sides."""
    source = body["path"][0] if ink.fill else body["path"]
    if ink.circle:
        source = _circle_arcs(source)
        target = max(target, body["width"])
        if not rigid:
            # A free ring can follow a displaced side, never stretch with it.
            shift = tuple(d if p >= c else -d for d, p, c in zip(shift, _center(ink.bounds), center))
            rigid = True
    dest = list(source)
    for i in [0, *(j for _, j, _ in ink.edges)]:
        for axis in (0, 1):
            v = source[i+axis]
            delta = shift[axis]
            if not rigid:
                rel = v*25.4-center[axis]
                if abs(rel) < fixed[axis]:
                    delta = 0
                else:
                    if abs(rel)+delta <= 0:
                        return None
                    if rel < 0:
                        delta = -delta
            if delta:
                dest[i+axis] = round(v+round(delta/25.4, 3), 9)
    for i, j, arc in ink.edges:
        x, y = source[j]-source[i], source[j+1]-source[i+1]
        u, v = dest[j]-dest[i], dest[j+1]-dest[i+1]
        if x*u+y*v <= 0 or abs(x*v-y*u) > 1e-7:
            return None
        if arc and (abs(x-u) > 1e-8 or abs(y-v) > 1e-8):
            return None
    if ink.fill:
        return dict(body, path=[dest])
    return dict(body, path=dest, width=target)


def _offsets(limit, step, span):
    # Small changes first. On ties prefer to preserve the footprint's aspect ratio.
    w, h = span
    for n in range(limit//step+1):
        for i in sorted(range(-n, n+1), key=lambda x: abs(abs(x)*h-(n-abs(x))*w)):
            j = n-abs(i)
            yield i*step, j*step
            if j:
                yield i*step, -j*step


def fit(rows, pads, *, width, gap, mask):
    """Fit unrotated native mil paths to local integer-micron pad bounds."""
    _check(all(type(v) is int and 0 <= v <= 10000 for v in (width, gap, mask))
           and min(width, gap) > 0, "丝印工艺参数无效")
    _check(isinstance(rows, (list, tuple)) and 0 < len(rows) <= 128 and
           isinstance(pads, (list, tuple)) and 0 < len(pads) <= 256, "需要有界的丝印和焊盘列表")
    windows = []
    for pad in pads:
        _check(isinstance(pad, (list, tuple)) and len(pad) == 4
               and all(type(v) is int and abs(v) <= 1000000 for v in pad)
               and pad[0] < pad[2] and pad[1] < pad[3], "需要整数微米焊盘外框")
        windows.append(_grow(pad, mask))
    envelope = _box([p for w in windows for p in (w[:2], w[2:])])
    center = _center(envelope)
    span = envelope[2]-envelope[0], envelope[3]-envelope[1]
    items, original, ids = [], [], set()
    for row in rows:
        _check(isinstance(row, (list, tuple)) and len(row) == 3, "封装丝印记录无效")
        kind, uid, body = row
        _check(kind in ("POLY", "FILL") and type(uid) is str and uid.strip() and uid not in ids
               and type(body) is dict and type(body.get("layerId")) is int and body["layerId"] == 3,
               "封装丝印标识或图层错误")
        _check(body.get("locked", False) is False, "封装丝印已锁定 "+uid)
        ids.add(uid)
        items.append((kind, uid, deepcopy(body)))
        original.append(_read(kind, body))
    cost = sum(len(ink.cells) for ink in original)
    _check(cost <= 4096 and cost*len(pads) <= 100000, "丝印配对超限")
    current = list(original)
    dirty = {i for i, ink in enumerate(original) if not ink.clears(windows, gap)
             or not ink.fill and items[i][2]["width"]*25.4 < width}
    circles = {i for i, ink in enumerate(original) if ink.circle}
    outline = {i for i in dirty if not original[i].fill and not original[i].circle}
    # Include attached, already clear spans so no joint is torn apart.
    while True:
        linked = {i for i, ink in enumerate(original) if i not in outline and not ink.fill and not ink.circle
                  and any(ink.touches(original[j]) for j in outline)}
        if not linked:
            break
        outline.update(linked)
    budget = 1500000
    target = ceil(width*1000/25.4)/1000

    def adjust(indices, rigid):
        nonlocal budget
        fixed = _anchors(indices, items, original, center) if not rigid else None
        # Leave a clean mark untouched unless a moving edge would hit or detach it.
        following = circles-dirty if not rigid else set()
        indices = [*indices, *sorted(following)]
        for delta in _offsets(1000 if not rigid else 500, 20, span):
            proposed = {}
            for i in indices:
                kind, uid, body = items[i]
                ink = original[i]
                if i in following:
                    if all(ink.touches(other) == ink.touches(original[j])
                           for j, (_, other) in proposed.items()):
                        proposed[i] = (body, ink)
                        continue
                    if sum(map(abs, delta)) > 500:
                        break
                budget -= len(ink.cells)*len(pads)
                _check(budget >= 0, "封装丝印搜索预算耗尽")
                candidate = _move(body, ink, center, delta, rigid,
                                  target if i in dirty else body["width"], fixed)
                if candidate is None:
                    break
                view = _read(kind, candidate, verify=False)
                if not view.clears(windows, gap):
                    break
                if (ink.fill or ink.circle) and not _same_mark(ink.bounds, view.bounds, windows):
                    break
                if any(view.touches(other) != ink.touches(original[j])
                       for j, other in enumerate(current) if j not in indices):
                    break
                if any(view.touches(other) != ink.touches(original[j])
                       for j, (_, other) in proposed.items()):
                    break
                proposed[i] = (candidate, view)
            else:
                for i, (candidate, view) in proposed.items():
                    items[i] = (*items[i][:2], candidate)
                    current[i] = view
                return True
        return False

    if outline:
        group = sorted(outline)
        _check(adjust(group, False) or adjust(group, True), "无法保留封装丝印轮廓及净距")
    for i in sorted(dirty-outline):
        _check(adjust([i], True), "无法保留封装丝印标记 "+items[i][1])
    corners = []
    for kind, uid, body in items:
        ink = _read(kind, body)
        _check(ink.clears(windows, gap) and (ink.fill or body["width"]*25.4 >= width),
               "封装丝印复测失败 "+uid)
        corners.extend([ink.bounds[:2], ink.bounds[2:]])
    l, b, r, t = _box(corners)
    return items, [floor(l), floor(b), ceil(r), ceil(t)]
