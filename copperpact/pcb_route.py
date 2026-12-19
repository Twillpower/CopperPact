"""Bounded deterministic copper routing for explicitly selected pad pairs."""

from itertools import islice
from math import isqrt

from .contract import digest, fields, string


def _require(ok, reason="布线约束无效"):
    if not ok:
        raise ValueError(reason)


def _number(n):
    return type(n) is int and 0 < n <= 10**7


def _coords(values, size):
    _require(type(values) is list and len(values) == size and
             all(type(x) is int and abs(x) <= 10**7 for x in values), "坐标须为整数微米")
    return values


def _box(values):
    l, b, r, t = _coords(values, 4)
    _require(l < r and b < t, "无效外廓")
    return l, b, r, t


def _inside(board, p, margin=0):
    l, b, r, t = board
    x, y = p
    return l + margin <= x <= r - margin and b + margin <= y <= t - margin


def _validate(spec):
    _require(type(spec) is dict)
    fields(spec, ("board", "unit", "edge", "gap", "min_width", "step",
                  "pads", "keepouts", "requests") + (("bridge",) if "bridge" in spec else ()))
    _require(spec["unit"] == "um" and all(_number(spec[k]) for k in
             ("edge", "gap", "min_width", "step")))
    board = _box(spec["board"])
    for key in ("pads", "keepouts", "requests"):
        _require(type(spec[key]) is list and len(spec[key]) <= 10000)
    _require(spec["requests"], "未选择待布线端点")
    for box in spec["keepouts"]:
        _box(box)
    pads = {}
    for pad in spec["pads"]:
        fields(pad, ("id", "net", "at", "box"))
        name = pad["id"]
        string(name)
        if pad["net"] is not None:
            string(pad["net"])
        p = _coords(pad["at"], 2)
        _require(name not in pads and _inside(_box(pad["box"]), p) and
                 _inside(board, p), "焊盘重名、中心越界或未被外廓覆盖")
        pads[name] = pad
    pairs = set()
    for job in spec["requests"]:
        fields(job, ("a", "b", "width", "limit"))
        a, b = job["a"], job["b"]
        string(a)
        string(b)
        pair = frozenset((a, b))
        _require(a in pads and b in pads and pair not in pairs and
                 pads[a]["at"] != pads[b]["at"] and pads[a]["net"] is not None and
                 pads[a]["net"] == pads[b]["net"], "重复连接、端点缺失或网络不符")
        _require(_number(job["width"]) and job["width"] >= spec["min_width"] and
                 _number(job["limit"]), "线宽或长度限制无效")
        pairs.add(pair)
    return pads


def _bridges(spec, pads):
    if "bridge" not in spec:
        return set()
    data = spec["bridge"]
    sizes = ("drill", "diameter", "ring", "clearance", "escape")
    fields(data, sizes + ("pairs", "through"))
    _require(all(_number(data[k]) for k in sizes) and
             data["diameter"] >= data["drill"] + 2*data["ring"], "过孔尺寸或孔环无效")
    holes = data["through"]
    _require(type(holes) is list and all(type(k) is str and k in pads for k in holes)
             and len(set(holes)) == len(holes), "贯通焊盘清单无效")
    allowed = {(q["a"], q["b"]) for q in spec["requests"]}
    pairs = set()
    _require(type(data["pairs"]) is list)
    for pair in data["pairs"]:
        _require(type(pair) is list and len(pair) == 2 and
                 all(type(k) is str for k in pair) and tuple(pair) in allowed and
                 tuple(pair) not in pairs, "过孔连接授权不符")
        pairs.add(tuple(pair))
    return pairs


def _bounds(p, q):
    x, y = p
    u, v = q
    return min(x, u), min(y, v), max(x, u), max(y, v)


def _near(b1, b2, d):
    return (b1[0] < b2[2] + d and b2[0] < b1[2] + d and
            b1[1] < b2[3] + d and b2[1] < b1[3] + d)


def _separate(p, q, box, d):
    """A separating axis proves clearance. Never round a required gap down."""
    if not _near(_bounds(p, q), box, d):
        return True
    x, y = p
    u, v = q
    if x == u or y == v:
        return False
    l, b, r, t = box
    # Projection of a circular margin on the non-unit diagonal normal.
    m = isqrt(2 * d * d - 1) + 1
    if (u > x) == (v > y):
        return x - y <= l - t - m or x - y >= r - b + m
    return x + y <= l + b - m or x + y >= r + t + m


def _length(points):
    total = 0
    prev = None
    for p, q in zip(points, points[1:]):
        x, y = q[0] - p[0], q[1] - p[1]
        _require((x or y) and (not x or not y or abs(x) == abs(y)), "非法线段")
        if prev:
            _require(x * prev[0] + y * prev[1] > 0, "转角过大")
        prev = x, y
        total += isqrt(x*x + y*y - 1) + 1
    return total


def _candidates(a, b, step):
    # Work along the dominant axis. All paths advance monotonically along it.
    swap = abs(b[0] - a[0]) < abs(b[1] - a[1])
    i = int(swap)
    w, h = abs(b[i] - a[i]), abs(b[1-i] - a[1-i])
    sx = 1 if b[i] >= a[i] else -1
    sy = 1 if b[1-i] >= a[1-i] else -1

    def to_board(x, y):
        p = [a[i] + sx*x, a[1-i] + sy*y]
        return p[::-1] if swap else p

    def path(*corners):
        out = [a]
        for c in (*corners, (w, h)):
            p = to_board(*c)
            if p != out[-1]:
                out.append(p)
        return out

    run = w - h
    if not h or not run:
        yield [a, b]
    else:
        yield path((h, h))
        yield path((run, 0))
        for x in dict.fromkeys([run//2, h//2, *range(step, min(w, 12*step), step)]):
            if 0 < x < run:
                yield path((x, 0), (x+h, h))
                yield path((run-x, 0), (w-x, h))
            if 0 < x < h:
                yield path((x, x), (run+x, x))
    # Step around a blocker on either side, with tangent entry and exit.
    for offset in range(step, 17*step, step):
        for y in (-offset, h + offset):
            left, right = abs(y), abs(y-h)
            chamfer = min(left, right, w//3)
            if not chamfer:
                continue
            for ramp in dict.fromkeys([min(w//3, max(left, right)), chamfer]):
                u, v = min(left, ramp), min(right, ramp)
                sign = 1 if y > 0 else -1
                yield path((0, y-sign*u), (u, y), (w-v, y), (w, y-sign*v))


class _Board:
    def __init__(self, spec):
        self.pads = _validate(spec)
        self.spec = spec
        self.tracks = []
        self.bottom = []
        self.vias = []
        self.allowed = _bridges(spec, self.pads)

    def _via_distance(self, radius):
        data = self.spec["bridge"]
        return radius + max(data["clearance"], self.spec["gap"]) + (data["diameter"] + 1)//2

    def _exits(self, key, width):
        """Short, straight top fan-outs. A via may never land in a pad."""
        spec, pad = self.spec, self.pads[key]
        data = spec["bridge"]
        x, y = pad["at"]
        l, b, r, t = pad["box"]
        radius = (data["diameter"] + 1)//2
        half = (width + 1)//2
        gap = half + spec["gap"]
        margin = self._via_distance(0)
        area = _bounds([x, y], [x, y])
        near = [(k, q["box"]) for k, q in self.pads.items()
                if _near(area, q["box"], data["escape"] + margin)]
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1),
                       (1, 1), (-1, 1), (1, -1), (-1, -1)):
            distances = []
            if dx:
                distances.append(r-x if dx > 0 else x-l)
            if dy:
                distances.append(t-y if dy > 0 else y-b)
            for step in range(3):
                n = min(distances) + margin + step * spec["step"]
                p = [x + dx*n, y + dy*n]
                length = _length([pad["at"], p])
                if length > data["escape"] or not _inside(spec["board"], p, radius + spec["edge"]):
                    break
                start = pad["at"]
                if any(not _separate(p, p, box, margin) or
                       (k != key and not _separate(start, p, box, gap)) for k, box in near):
                    continue
                if any(not _separate(p, p, box, margin) or not _separate(start, p, box, gap)
                       for box in spec["keepouts"]):
                    continue
                if any(not _separate(u, v, _bounds(p, p), margin + rad)
                       for u, v, _, rad in self.tracks + self.bottom):
                    continue
                if any(not _separate(start, p, _bounds(u, v), gap + rad) and
                       not _separate(u, v, _bounds(start, p), gap + rad)
                       for u, v, _, rad in self.tracks):
                    continue
                if any(not _separate(start, p, _bounds(o, o), self._via_distance(half))
                       or not _separate(p, p, _bounds(o, o), margin + radius) for o in self.vias):
                    continue
                yield p, length
                break

    def _bridge(self, job):
        spec = self.spec
        a, b, width = job["a"], job["b"], job["width"]
        if (a, b) not in self.allowed:
            return None
        data = spec["bridge"]
        if width > data["diameter"]:
            return None
        start, end = self.pads[a]["at"], self.pads[b]["at"]
        radius = (width + 1)//2
        if not all(_inside(spec["board"], p, radius + spec["edge"]) for p in (start, end)):
            return None
        first, last = list(self._exits(a, width)), list(self._exits(b, width))
        boxes = spec["keepouts"] + [self.pads[k]["box"] for k in data["through"]]
        choices = []
        for u, left in first:
            for v, right in last:
                if (not _separate(u, u, _bounds(v, v),
                                  self._via_distance((data["diameter"] + 1)//2)) or
                        not _separate(start, u, _bounds(v, v), self._via_distance(radius)) or
                        not _separate(end, v, _bounds(u, u), self._via_distance(radius)) or
                        not _separate(start, u, _bounds(end, v), width)):
                    continue
                # Try the shortest octilinear alternatives on the opposite side.
                for path in islice(_candidates(u, v, spec["step"]), 4):
                    length = left + _length(path) + right
                    if length <= job["limit"]:
                        choices.append((length, len(path), path))
        for length, _, path in sorted(choices):
            segments = list(zip(path, path[1:]))
            gap = spec["gap"] + radius
            if any(not _separate(p, q, box, gap) for p, q in segments for box in boxes):
                continue
            if any(not _separate(p, q, _bounds(u, v), gap + r)
                   and not _separate(u, v, _bounds(p, q), gap + r)
                   for p, q in segments for u, v, _, r in self.bottom):
                continue
            if any(not _separate(p, q, _bounds(o, o), self._via_distance(radius))
                   for p, q in segments for o in self.vias):
                continue
            for p, q in segments:
                self.bottom.append((p, q, (), radius))
            self.tracks.extend([(start, path[0], (a,), radius), (end, path[-1], (b,), radius)])
            self.vias.extend([path[0], path[-1]])
            return dict(a=a, b=b, net=self.pads[a]["net"], width=width,
                        points=[start.copy(), *path, end.copy()], length_um=length,
                        via=dict(diameter=data["diameter"], drill=data["drill"]))
        return None

    def search(self, job, choices=None):
        spec = self.spec
        a, b, width = job["a"], job["b"], job["width"]
        start, end = self.pads[a]["at"], self.pads[b]["at"]
        gap = spec["gap"] + (width + 1)//2
        edge = spec["edge"] + (width + 1)//2
        # Any point of a permitted path is within its length budget of the start.
        region = _bounds(start, end)
        reach = job["limit"] + gap
        boxes = [p["box"] for key, p in self.pads.items()
                 if key not in (a, b) and _near(region, p["box"], reach)]
        boxes.extend(spec["keepouts"])
        nearby = [(p, q, ids, gap + r) for p, q, ids, r in self.tracks
                  if _near(region, _bounds(p, q), reach + r)]
        terminals = {a: start, b: end}

        def clear(p, q):
            if any(not _separate(p, q, _bounds(o, o), self._via_distance((width+1)//2))
                   for o in self.vias):
                return False
            for box in boxes:
                if not _separate(p, q, box, gap):
                    return False
            for u, v, ids, distance in nearby:
                if (_separate(p, q, _bounds(u, v), distance) or
                        _separate(u, v, _bounds(p, q), distance)):
                    continue
                # Only permit diverging rays at one physically shared terminal.
                for key in ids:
                    o = terminals.get(key)
                    if o in (p, q) and o in (u, v):
                        x, y = q if o == p else p
                        s, t = v if o == u else u
                        if (x-o[0])*(s-o[0]) + (y-o[1])*(t-o[1]) <= 0:
                            break
                else:
                    return False
            return True

        choices_generated = choices is None
        if choices_generated:
            choices = _candidates(start, end, spec["step"])
        for points in choices:
            _require(type(points) is list and 2 <= len(points) <= 6 and
                     points[0] == start and points[-1] == end, "布线端点不符")
            if not all(_inside(spec["board"], _coords(p, 2), edge) for p in points):
                continue
            length = _length(points)
            if length > job["limit"]:
                continue
            segments = list(zip(points, points[1:]))
            if not all(clear(p, q) for p, q in segments):
                continue
            if any(not _separate(p, q, _bounds(u, v), width)
                   for i, (p, q) in enumerate(segments) for u, v in segments[i+2:]):
                continue
            for p, q in segments:
                self.tracks.append((p, q, (a, b), (width + 1)//2))
            return dict(a=a, b=b, net=self.pads[a]["net"], width=width,
                        points=[p.copy() for p in points], length_um=length)
        return self._bridge(job) if choices_generated else None


def verify_routes(spec, routes):
    """Check the ordered subset of requested routes, including mutual conflicts."""
    board = _Board(spec)
    _require(type(routes) is list)
    remaining = iter(spec["requests"])
    for row in routes:
        _require(type(row) is dict and "a" in row and "b" in row)
        job = next((r for r in remaining if (r["a"], r["b"]) == (row["a"], row["b"])), None)
        _require(job is not None)
        if "via" in row:
            _require(digest(board.search(job)) == digest(row), "过孔走线与授权候选不符")
        else:
            fields(row, ("a", "b", "net", "width", "points", "length_um"))
            _require(_number(row["width"]) and _number(row["length_um"]) and
                     board.search(job, [row["points"]]) == row, "走线与输入或净空不符")
    return True


def route(spec):
    board = _Board(spec)
    routes, blocked = [], []
    for job in spec["requests"]:
        row = board.search(job)
        if row is None:
            blocked.append(dict(a=job["a"], b=job["b"], reason="no_clear_path_within_budget"))
        else:
            routes.append(row)
    return dict(mode="offline", status="review_required", release_allowed=False,
                input_sha256=digest(spec), unit="um", routes=routes, blocked=blocked)
