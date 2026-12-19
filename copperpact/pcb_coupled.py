"""Plan surface clocks and paired paths across declared transition sites."""

from collections import Counter
from math import hypot, sqrt

from .contract import digest, fields, string
from .pcb_batch import (_Router, _Mask, _apart, _bounds, _box, _copper, _expand,
                        _lead, _list, _shape, _size)


def _check(ok, message="成组布线输入无效"):
    if not ok:
        raise ValueError(message)


def _length(lines):
    return sum(hypot(u-x, v-y) for _, _, _, x, y, u, v in lines)


def _axis(x, y, u, v):
    return ((u > x) - (u < x), (v > y) - (v < y))


def _cross(a, b):
    return a[0]*b[1] - a[1]*b[0]


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1]


def _parallel(a, b, pitch, tolerance):
    """Count matching disjoint intervals along each source segment only once."""
    total = 0
    for _, side, _, x, y, u, v in a:
        axis = _axis(x, y, u, v)
        scale = hypot(*axis)
        length = _dot(axis, (u-x, v-y))
        spans = []
        for _, layer, _, i, j, r, t in b:
            if side != layer or _axis(i, j, r, t) != axis:
                continue
            if abs(abs(_cross(axis, (i-x, j-y)))/scale - pitch) > tolerance:
                continue
            start, end = _dot(axis, (i-x, j-y)), _dot(axis, (r-x, t-y))
            spans.append((max(start, 0), min(end, length)))
        high = 0
        for l, r in sorted(spans):
            total += max(0, r - max(l, high))/scale
            high = max(high, r)
    return total


def _intersection(origin, ray, axis, offset):
    denom = _cross(axis, ray)
    if not denom:
        return None
    d, rem = divmod(offset - _cross(axis, origin), denom)
    if rem or d < 0:
        return None
    return (origin[0]+d*ray[0], origin[1]+d*ray[1])


def _project(start, end, other, pitch):
    """Translate one lane's support line and solve the two fanout miters."""
    for _, _, _, x, y, u, v in other:
        dx, dy = axis = _axis(x, y, u, v)
        # The two adjacent octilinear directions offer a 45-degree miter.
        m = ((dx-dy, dx+dy), (dx+dy, dy-dx))
        rays = [_axis(0, 0, *a) for a in m]
        shift = round(pitch*hypot(dx, dy))
        for delta in (-shift, shift):
            c = _cross(axis, (x, y)) + delta
            for i in rays:
                p = _intersection(start, i, axis, c)
                for j in rays:
                    q = _intersection(end, (-j[0], -j[1]), axis, c)
                    if p and q and _dot(axis, p) < _dot(axis, q):
                        yield [start, p, q, end]


class _Window(_Router):
    """Local search grid, retaining even obstacles whose endpoints lie outside."""

    def __init__(self, spec):
        config = {k: spec[k] for k in ("unit", "board", "edge", "gap", "pitch",
                  "min_width", "via", "keepouts", "pads", "lines", "vias", "budget")}
        config.update(connected=[], jobs=[], preferred=[])
        w, h = _list(config["board"], 2)
        _check(_size(w) and _size(h) and _size(config["pitch"]))
        x, y, u, v = _box(spec["window"])
        _check(0 <= x < u <= w and 0 <= y < v <= h)
        # Validate the complete snapshot before translating to local coordinates.
        super().__init__(dict(config, pitch=max(config["pitch"], max(w, h)//1000)))
        features = self.features
        self.spec, self.board, self.step = config, [u-x, v-y], config["pitch"]
        self.offset = (x, y)
        self.holes = _Mask(self.board, self.step, self.edge+(self.dia+1)//2)
        self.pads = {k: (n, l, (i-x, j-y)) for k, (n, l, (i, j)) in self.pads.items()}
        self.features = []
        offset = x, y, x, y, x+y, x+y, x-y, x-y
        for owner, layer, shape, radius, hole in features:
            local = tuple(q-d for q, d in zip(shape, offset))
            self.add(owner, layer, local, radius, hole)

    def transition(self, row):
        ident, anchor, region = _list(row, 3)
        string(ident)
        string(anchor)
        _check(ident not in self.pads and anchor in self.pads)
        name = self.pads[anchor][0]
        _check(name is not None)
        a, c, b, d = _box(region)
        _check(b-a >= self.step and d-c >= self.step, "换层区域小于一个网格")
        ox, oy = self.offset
        a, c, b, d = a-ox, c-oy, b-ox, d-oy
        _check(0 <= a and b <= self.board[0] and 0 <= c and d <= self.board[1])
        x, y = (a+b)//2, (c+d)//2
        l, bottom, r, t = self.holes.limits
        blocked = []
        area = _shape((a, c, b, d))
        for _, _, shape, radius, hole in self.features:
            dist = self.clear + (self.dia+1)//2 + radius
            if hole:
                dist = max(dist, self.spacing)
            expanded = _expand(shape, dist)
            if not _apart(area, expanded):
                blocked.append(expanded)
        # Prefer the middle of the allowed window and expand by grid rings.
        # Keep the search bounded even if an input window spans the board.
        mx, my = x, y
        for ring in range(min(max(b-a, d-c)//self.step + 1, 65)):
            choices = []
            for i in range(-ring, ring+1):
                for j in range(-ring, ring+1):
                    if max(abs(i), abs(j)) != ring:
                        continue
                    x, y = mx+i*self.step, my+j*self.step
                    if not (a <= x <= b and c <= y <= d and l < x < r and bottom < y < t):
                        continue
                    point = _shape((x, y, x, y))
                    if all(_apart(point, obj) for obj in blocked):
                        choices.append((i*i+j*j, x, y))
            if choices:
                _, x, y = min(choices)
                break
        else:
            raise ValueError("换层区域内未找到合规位置")
        self.pads[ident] = name, 0, (x, y)
        self.parent[ident] = ident
        via = [name, x, y, self.dia, self.drill]
        self.via(via)
        return via

    def free(self, line):
        name, layer, width, x, y, u, v = line
        shape = _shape(_bounds(x, y, u, v), (x, y, u, v))
        edge = self.edge + (width+1)//2
        if not (edge < shape[0] and edge < shape[1] and
                shape[2] < self.board[0]-edge and shape[3] < self.board[1]-edge):
            return False
        for owner, side, other, radius, hole in self.features:
            if side in (0, layer) and owner != self.net_ids[name]:
                sep = radius + (width+1)//2 + (self.clear if hole else self.gap)
                if not _apart(shape, _expand(other, sep)):
                    return False
        return True

    def leg(self, a, b, layer, width, pair, previous):
        name, _, start = self.pads[a]
        end = self.pads[b][2]
        if pair:
            other, pitch, tolerance = pair
            direct = list(_lead(start, end))
            candidates = direct + list(_project(start, end, other, pitch))
            best = None
            for path in candidates:
                rows = [[name, layer, width, *p, *q] for p, q in zip(path, path[1:]) if p != q]
                score = _length(rows) - _parallel(rows, other, pitch, tolerance)
                if previous and rows:
                    prev = _axis(*previous[-1][3:])
                    heading = _axis(*rows[0][3:])
                    if prev != heading:
                        score += 2 if _dot(prev, heading) <= 0 else 1
                if rows and (not best or score < best[0]) and all(map(self.free, rows)):
                    best = score, rows
            if best:
                for row in best[1]:
                    self.line(row)
                return best[1]
        # Restrict through-pad access to the requested face. No implicit vias.
        pa, pb = self.pads[a], self.pads[b]
        self.pads[a], self.pads[b] = (name, layer, start), (name, layer, end)
        result = self.connect(a, b, width, 0)
        self.pads[a], self.pads[b] = pa, pb
        return result["lines"] if result else []


def _tune(board, parts, target):
    """Balance a short lane with a single three-segment offset, if it fits."""
    initial = sum(map(_length, parts))
    best = target-initial
    choice = None
    for idx, part in enumerate(parts):
        n, layer, w, x, y, _, _ = part[0]
        u, v = part[-1][-2:]
        vertical = abs(y-v) > abs(x-u)
        along, across = ((y, v), (x, u)) if vertical else ((x, u), (y, v))
        span = abs(along[0]-along[1])
        direction = 1 if along[0] < along[1] else -1
        extra = round((target-initial+_length(part)-span)/(sqrt(2)-1))
        for sign in (-1, 1):
            offset = round((sum(across)+sign*extra)/2)
            left, right = [abs(z-offset) for z in across]
            if left+right >= span or not min(left, right):
                continue
            q = [(along[0]+direction*left, offset), (along[1]-direction*right, offset)]
            points = [(x, y), *(p[::-1] if vertical else p for p in q), (u, v)]
            rows = [[n, layer, w, *a, *b] for a, b in zip(points, points[1:])]
            score = abs(target-initial+_length(part)-_length(rows))
            if score < best and all(map(board.free, rows)):
                choice, best = (idx, rows), score
    if choice:
        idx, rows = choice
        parts[idx] = rows
        for row in rows:
            board.line(row)


def _plan(board, spec):
    nodes = set(board.pads)
    vias = []
    faces = {}
    for row in _list(spec["transitions"]):
        key, anchor, _ = _list(row, 3)
        _check(type(anchor) is str and anchor in nodes)
        vias.append(board.transition(row))
        faces[key] = set()
    paths, selected = [], {}
    _check(_list(spec["paths"]))
    for row in spec["paths"]:
        mode, pins, layers, width, limit = _list(row, 5)
        _check(mode in ("surface", "path") and _size(limit))
        _check(2 <= len(_list(pins)) <= 128 and _list(layers, len(pins)-1))
        widths = [width]*len(layers) if _size(width) else _list(width, len(layers))
        _check(all(_size(w) and w >= spec["min_width"] for w in widths))
        _check(all(type(p) is str and p in board.pads for p in pins))
        name = board.pads[pins[0]][0]
        _check(name and all(board.pads[k][0] == name for k in pins), "路径端点异网")
        policy = mode, layers[0] if mode == 'surface' else None
        _check(selected.setdefault(name, policy) == policy, '同网路径策略不一致')
        if mode == "surface":
            _check(all(k in nodes for k in pins) and layers.count(layers[0]) == len(layers),
                   "同面路径禁止换层")
        for a, b, layer in zip(pins, pins[1:], layers):
            _check(type(layer) is int and layer in (1, 2))
            for k in (a, b):
                _check(board.pads[k][1] in (0, layer), "指定板面不可达")
                if k in faces:
                    faces[k].add(layer)
            _check(board.root(a) != board.root(b), "路径重复或闭环")
            board.join(a, b)
        paths.append((pins, layers, widths, limit))
    _check(all(len(v) == 2 for v in faces.values()), "换层位置未使用或只接一面")
    _check(all(len({board.root(k) for k, p in board.pads.items() if p[0] == n}) == 1
               for n in selected), "有遗漏的焊盘")
    _check(not any(r[0] in selected for r in spec["lines"] + spec["vias"]),
           "待布网络仍有存量铜")
    pairs, taken = {}, set()
    for pair in _list(spec["pairs"]):
        _check(len(_list(pair)) in (6, 7))
        i, j, pitch, tol, overlap, skew = pair[:6]
        total = None if len(pair) == 6 else pair[6]
        _check(len(pair) == 6 or type(total) is int and 0 <= total <= 10**7)
        _check(all(type(z) is int and 0 <= z < len(paths) and z not in taken for z in (i, j))
               and i < j)
        pa, la, wa, _ = paths[i]
        pb, lb, wb, _ = paths[j]
        _check(board.pads[pa[0]][0] != board.pads[pb[0]][0] and la == lb and wa == wb
               and [k in faces for k in pa] == [k in faces for k in pb], "配对层次或换层不一致")
        _check(_size(pitch) and all(type(z) is int and 0 <= z <= 10**7
                                   for z in (tol, overlap, skew)))
        _check(pitch >= max(wa)+spec["gap"] and tol < pitch and overlap > 0, "配对间隔或长度不足")
        pairs[j] = i, pitch, tol, overlap, skew, total
        taken.update((i, j))
    return vias, paths, pairs, taken


def _simple(lines):
    """Don't account a backtrack or closed loop as matched routed length."""
    previous = []
    for _, layer, _, x, y, u, v in lines:
        axis = _axis(x, y, u, v)
        shape = _shape(_bounds(x, y, u, v), (x, y, u, v))
        for i, (side, direction, other) in enumerate(previous):
            if layer != side:
                continue
            if i == len(previous)-1:
                if direction == (-axis[0], -axis[1]):
                    return False
            elif not _apart(shape, other):
                return False
        previous.append((layer, axis, shape))
    return True


def coupled(spec):
    """Return either a complete grouped preview or no geometry."""
    fields(spec, ("unit board edge gap min_width via pads keepouts lines vias "
                  "window pitch budget transitions paths pairs").split())
    board = _Window(spec)
    vias, paths, pairs, taken = _plan(board, spec)
    x, y = board.offset
    report = dict(mode="offline", unit="um", status="review_required",
                  release_allowed=False, input_sha256=digest(spec), lines=[], vias=[],
                  paths=[], pairs=[], violations=[])
    legs = []
    for j, (pins, layers, widths, limit) in enumerate(paths):
        parts = []
        for k, (a, b, face) in enumerate(zip(pins, pins[1:], layers)):
            info = None
            if j in pairs:
                i, pitch, tol, _, _, _ = pairs[j]
                info = legs[i][k], pitch, tol
            elif j in taken or type(spec["paths"][j][3]) is list:
                info = [], 0, 0
            part = board.leg(a, b, face, widths[k], info, parts[-1] if parts else [])
            if not part:
                report["violations"].append(dict(kind="blocked", path=j, leg=k))
                report.update(status="rejected")
                return report
            parts.append(part)
        if j in pairs:
            i, _, _, _, skew, _ = pairs[j]
            target = sum(map(_length, legs[i]))
            if sum(map(_length, parts)) + skew < target:
                _tune(board, parts, target)
        legs.append(parts)
        length = sum(map(_length, parts))
        report["paths"].append(dict(length_um=round(length, 3)))
        if length > limit:
            report["violations"].append(dict(kind="length", path=j))

    lines = _copper([], [{"lines": p} for row in legs for p in row])
    holes = Counter(row[0] for row in vias)
    for j, (i, pitch, tol, overlap, skew, total) in pairs.items():
        first, second = [[line for part in legs[t] for line in part] for t in (i, j)]
        delta = abs(_length(first)-_length(second))
        matched = min(_parallel(first, second, pitch, tol), _parallel(second, first, pitch, tol))
        report["pairs"].append(dict(paths=[i, j], skew_um=round(delta, 3),
                                    matched_um=round(matched, 3)))
        if not _simple(first) or not _simple(second):
            report["violations"].append(dict(kind="loop", paths=[i, j]))
        if total is not None:
            nets = (first[0][0], second[0][0])
            lengths = [_length(row for row in lines if row[0] == n) for n in nets]
            diff = abs(lengths[0]-lengths[1])
            report["pairs"][-1].update(total_skew_um=round(diff, 3),
                                       via_counts=[holes[n] for n in nets])
            if diff > total or holes[nets[0]] != holes[nets[1]]:
                report["violations"].append(dict(kind="total", paths=[i, j]))
        if matched < overlap or delta > skew:
            report["violations"].append(dict(kind="pair", paths=[i, j]))
    if report["violations"]:
        report.update(status="rejected")
        return report

    report["lines"] = [[n, l, w, a+x, b+y, u+x, v+y]
                       for n, l, w, a, b, u, v in lines]
    report["vias"] = [[n, a+x, b+y, dia, dr] for n, a, b, dia, dr in vias]
    return report
