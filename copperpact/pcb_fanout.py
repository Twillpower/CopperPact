"""Incremental top-layer breakouts to proposed inner copper regions."""

from collections import defaultdict
from itertools import islice
from math import dist

from .contract import digest, fields, string
from .pcb_route import (_bounds, _box, _candidates, _coords, _inside, _length,
                        _near, _number, _require, _separate)
from .pcb_rules import _line_gap, _point_line


def _edges(zone):
    points = zone["points"]
    return list(zip(points, points[1:] + points[:1]))


def _covers(edges, p, margin):
    x, y = p
    if sum((a[1] > y) != (b[1] > y) and a[0] > x for a, b in edges) % 2 == 0:
        return False
    return all(_point_line(p, a, b) >= margin for a, b in edges)


def _zones(spec):
    zones = {}
    for z in spec["zones"]:
        fields(z, ("net", "level", "points"))
        string(z["net"])
        points = z["points"]
        _require(z["net"] not in zones and _number(z["level"]) and z["level"] >= 2
                 and type(points) is list and 4 <= len(points) <= 256, "分区标识或轮廓无效")
        for p in points:
            _require(_inside(spec["board"], _coords(p, 2), spec["edge"]), "分区越界")
        edges = _edges(z)
        for i, (a, b) in enumerate(edges):
            _require((a[0] == b[0]) != (a[1] == b[1]), "分区需要正交边")
            for j, (u, v) in enumerate(edges[:i]):
                if j != i-1 and not (j == 0 and i == len(edges)-1):
                    _require(_line_gap(a, b, u, v) > 0, "分区自交")
        for old in spec["zones"][:len(zones)]:
            if old["level"] == z["level"]:
                other = zones[old["net"]]
                _require(not _covers(other, points[0], 0) and not _covers(edges, other[0][0], 0)
                         and all(_line_gap(a, b, u, v) >= spec["gap"] for a, b in edges for u, v in other),
                         "同层分区重叠或间隙不足")
        zones[z["net"]] = edges
    return zones


def _validate(spec):
    tables = ("pads", "lines", "vias", "zones", "requests", "keepouts")
    dims = ("edge", "gap", "min_width", "step")
    fields(spec, ("unit", "board", "via") + dims + tables)
    _require(spec["unit"] == "um" and all(_number(spec[x]) for x in dims))
    for name in tables:
        _require(type(spec[name]) is list and len(spec[name]) <= 20000)
    _require(1 <= len(spec["zones"]) <= 64 and spec["requests"], "需要分区和扇出请求")
    board = _box(spec["board"])
    for box in spec["keepouts"]:
        _box(box)
    via = spec["via"]
    fields(via, ("diameter", "drill", "ring", "clearance", "pitch"))
    _require(all(_number(n) for n in via.values()) and
             via["diameter"] >= via["drill"] + 2*via["ring"], "过孔尺寸或孔环无效")
    zones = _zones(spec)
    pads = {}
    for row in spec["pads"]:
        fields(row, ("id", "net", "at", "box", "through"))
        key = row["id"]
        string(key)
        if row["net"] is not None:
            string(row["net"])
        p = _coords(row["at"], 2)
        _require(key not in pads and _inside(board, p) and _inside(_box(row["box"]), p)
                 and type(row["through"]) is bool, "焊盘重名、越界或类型不符")
        pads[key] = row
    for row in spec["lines"]:
        fields(row, ("net", "layer", "start", "end", "width"))
        string(row["net"])
        _require(_number(row["width"]) and _number(row["layer"]) and row["layer"] <= 2
                 and all(_inside(board, _coords(row[k], 2)) for k in ("start", "end"))
                 and row["start"] != row["end"], "原始线段无效")
    for row in spec["vias"]:
        fields(row, ("net", "center", "diameter", "drill"))
        string(row["net"])
        _require(_inside(board, _coords(row["center"], 2)) and _number(row["drill"]) and
                 _number(row["diameter"]) and row["diameter"] > row["drill"], "原始过孔无效")
    jobs = {}
    for job in spec["requests"]:
        fields(job, ("pad", "width", "limit", "share"))
        k = job["pad"]
        string(k)
        _require(k in pads and k not in jobs and pads[k]["net"] in zones and
                 all(_number(job[x]) for x in ("width", "limit", "share")) and
                 job["share"] <= job["limit"] and job["width"] >= spec["min_width"],
                 "扇出目标、线宽或长度限制无效")
        jobs[k] = job
    return pads, zones, jobs


class _Board:
    """Reachability is through observed endpoints, never through a hypothetical plane."""
    def __init__(self, spec):
        self.pads, self.zones, self.jobs = _validate(spec)
        self.spec = spec
        self.lines = spec["lines"].copy()
        self.vias = spec["vias"].copy()
        self.graph = defaultdict(set)
        self.reached = set()
        self.radius = (spec["via"]["diameter"] + 1) // 2
        self.clearance = max(spec["via"]["clearance"], spec["gap"])
        for pad in self.pads.values():
            if pad["through"]:
                self._via(pad["net"], pad["at"], 0, pad["box"])
        for v in self.vias:
            self._via(v["net"], v["center"], (v["diameter"] + 1) // 2)
        for line in self.lines:
            self._join(line["net"], line["layer"], line["start"], line["end"])

    def _reach(self, key):
        todo = [key]
        while todo:
            k = todo.pop()
            if k not in self.reached:
                self.reached.add(k)
                todo.extend(self.graph[k])

    def _join(self, net, layer, p, q):
        a, b = (net, layer, *p), (net, layer, *q)
        self.graph[a].add(b)
        self.graph[b].add(a)
        if a in self.reached or b in self.reached:
            self._reach(b if a in self.reached else a)

    def _via(self, net, p, radius, pad_box=None):
        if net not in self.zones:
            return
        a, b = (net, 1, *p), (net, 2, *p)
        self.graph[a].add(b)
        self.graph[b].add(a)
        bounds = pad_box or _bounds(p, p)
        if any(_near(bounds, box, radius + self.clearance) for box in self.spec["keepouts"]):
            return
        edges = self.zones[net]
        if pad_box and any(_near(bounds, _bounds(u, v), self.clearance) for u, v in edges):
            return
        if _covers(edges, p, radius + self.clearance):
            self._reach(a)

    def access(self, k):
        pad = self.pads[k]
        return (pad["net"], 1, *pad["at"]) in self.reached

    def commit(self, row):
        net, points = row["net"], row["points"]
        if row["via"]:
            self.vias.append(dict(row["via"], net=net, center=points[-1]))
            self._via(net, points[-1], self.radius)
        for p, q in zip(points, points[1:]):
            self.lines.append(dict(net=net, start=p, end=q, layer=1, width=row["width"]))
            self._join(net, 1, p, q)
        _require(self.access(row["pad"]), "缺少可达的分区接入点")


class _Search:
    def __init__(self, board, job):
        self.board, self.job = board, job
        self.spec = spec = board.spec
        self.pad = board.pads[job["pad"]]
        self.net = self.pad["net"]
        self.start = self.pad["at"]
        self.half = (job["width"] + 1) // 2
        self.radius = board.radius
        self.clear = board.clearance
        self.margin = self.radius + self.clear
        self.track_gap = self.half + spec["gap"]
        self.via = {k:spec["via"][k] for k in ("diameter", "drill")}
        touch = _bounds(self.start, self.start)
        reach = job["limit"] + max(self.margin, self.track_gap, self.half + self.clear)
        self.pads = [p for p in board.pads.values() if _near(touch, p["box"], reach)]
        self.lines = []
        for line in board.lines:
            p, q, r = line["start"], line["end"], (line["width"] + 1) // 2
            if _near(touch, _bounds(p, q), reach + r):
                self.lines.append((p, q, r, line["layer"], line["net"]))
        self.vias = [(v["center"], (v["diameter"] + 1) // 2, v["net"]) for v in board.vias]

    def site(self, p):
        if (self.job["width"] > self.via["diameter"] or
                not _inside(self.spec["board"], p, self.spec["edge"] + self.radius) or
                not _covers(self.board.zones[self.net], p, self.margin)):
            return False
        for pad in self.pads:
            if not _separate(p, p, pad["box"], self.margin):
                return False
        for box in self.spec["keepouts"]:
            if not _separate(p, p, box, self.margin):
                return False
        for u, v, r, _, _ in self.lines:
            if _point_line(p, u, v) < self.margin + r:
                return False
        pitch = self.spec["via"]["pitch"]
        for u, r, _ in self.vias:
            if dist(p, u) < max(self.margin + r, pitch):
                return False
        return True

    def path(self, points):
        if not all(_inside(self.spec["board"], p, self.half + self.spec["edge"]) for p in points):
            return False
        for a, b in zip(points, points[1:]):
            for q in self.pads:
                if q["net"] != self.net and not _separate(a, b, q["box"], self.track_gap):
                    return False
            for box in self.spec["keepouts"]:
                if not _separate(a, b, box, self.track_gap):
                    return False
            for u, v, r, layer, net in self.lines:
                if layer != 1:
                    continue
                if net == self.net and (a in (u, v) or b in (u, v)):
                    # Disallow retracing a protected segment.
                    origin = a if a in (u, v) else b
                    p, q = b if origin == a else a, v if origin == u else u
                    if _point_line(p, u, v) == 0 or _point_line(q, a, b) == 0:
                        return False
                elif _line_gap(a, b, u, v) < self.track_gap + r:
                    if (net != self.net or a != self.start or
                            not any(_inside(self.pad["box"], p) for p in (u, v)) or
                            _line_gap(a, b, u, v) < 1):
                        return False
            for u, r, net in self.vias:
                if not (net == self.net and u == points[-1]):
                    if _point_line(u, a, b) < self.half + self.clear + r:
                        return False
        return True

    def check(self, row):
        fields(row, ("pad", "net", "points", "width", "via"))
        pts = row["points"]
        _require(row["net"] == self.net and _number(row["width"]) and
                 row["width"] == self.job["width"] and type(pts) is list and 2 <= len(pts) <= 4
                 and pts[0] == self.start, "扇出起点、线宽或网络不符")
        for p in pts:
            _coords(p, 2)
        length = _length(pts)
        if row["via"] is not None:
            _require(digest(row["via"]) == digest(self.via) and self.site(pts[-1]),
                     "过孔位置、接入区或尺寸无效")
        else:
            _require((self.net, 1, *pts[-1]) in self.board.reached and length <= self.job["share"],
                     "复用节点未接入或距离过远")
        _require(length <= self.job["limit"] and self.path(pts), "扇出超长或间隙不足")

    def _choices(self):
        share, step = self.job["share"], self.spec["step"]
        nearby = sorted((dist(self.start, (x, y)), [x, y])
                        for net, layer, x, y in self.board.reached if net == self.net and layer == 1)
        for length, target in nearby:
            if length > share:
                break
            for path in islice(_candidates(self.start, target, step), 3):
                if len(path) <= 4 and _length(path) <= share:
                    yield path, None
        x, y = self.start
        l, b, r, t = self.pad["box"]
        limit = self.job["limit"]
        rays = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)):
            bounds = []
            if dx:
                bounds.append(r-x if dx > 0 else x-l)
            if dy:
                bounds.append(t-y if dy > 0 else y-b)
            for i in range(32):
                n = min(bounds) + self.margin + i*step
                end = [x + dx*n, y + dy*n]
                length = _length([self.start, end])
                if length > limit:
                    break
                rays.append((length, end))
        for _, end in sorted(rays):
            if self.site(end):
                yield [self.start, end], self.via
        # One dogleg can escape between two existing lines.
        for _, end in sorted(rays):
            for axis in (0, 1):
                for sign in (-1, 1):
                    target = end.copy()
                    target[axis] += sign * max(step, self.margin)
                    if not self.site(target):
                        continue
                    for path in islice(_candidates(self.start, target, step), 2):
                        if len(path) <= 4 and _length(path) <= limit:
                            yield path, self.via

    def search(self):
        for points, via in self._choices():
            if self.path(points):
                return dict(pad=self.job["pad"], net=self.net, width=self.job["width"],
                            points=[p.copy() for p in points], via=via)
        return None


def _result(board, additions):
    access = [k for k in board.jobs if board.access(k)]
    blocked = [k for k in board.jobs if not board.access(k)]
    return dict(mode="offline", status="review_required", release_allowed=False, unit="um",
                input_sha256=digest(board.spec), additions=additions, access=access, blocked=blocked)


def verify_fanout(spec, additions):
    """Validate supplied deltas against the unchanged input and prior accepted edits."""
    board = _Board(spec)
    _require(type(additions) is list)
    remaining = iter(board.jobs)
    for row in additions:
        _require(type(row) is dict and "pad" in row)
        k = next((p for p in remaining if p == row["pad"]), None)
        _require(k is not None and not board.access(k), "缺失、越序或重复的扇出请求")
        _Search(board, board.jobs[k]).check(row)
        board.commit(row)
    return _result(board, additions)


def fanout(spec):
    """Plan only incremental top copper and plated through vias."""
    board = _Board(spec)
    additions = []
    for k, job in board.jobs.items():
        if board.access(k):
            continue
        row = _Search(board, job).search()
        if row:
            board.commit(row)
            additions.append(row)
    return _result(board, additions)
