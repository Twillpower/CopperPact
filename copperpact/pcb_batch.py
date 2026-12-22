"""Incremental octilinear grid routing between declared electrical islands."""

from array import array
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from math import isqrt

from .contract import digest, fields, string


_MAX_GRID = 3000000


def _require(ok, reason="批量布线输入无效"):
    if not ok:
        raise ValueError(reason)


def _size(n):
    return type(n) is int and 0 < n <= 10**7


def _list(items, size=None):
    _require(type(items) is list and (size is None or len(items) == size))
    return items


def _box(box):
    l, b, r, t = _list(box, 4)
    _require(all(type(x) is int and abs(x) <= 10**7 for x in box) and l < r and b < t)
    return l, b, r, t


def _bounds(x, y, u, v):
    return min(x, u), min(y, v), max(x, u), max(y, v)


def _shape(bounds, line=None):
    # Four separating axes cover all horizontal, vertical and diagonal sweeps.
    l, b, r, t = bounds
    if line is None:
        return l, b, r, t, l+b, r+t, l-t, r-b
    x, y, u, v = line
    return l, b, r, t, min(x+y, u+v), max(x+y, u+v), min(x-y, u-v), max(x-y, u-v)


def _expand(shape, radius):
    l, b, r, t, s, z, u, v = shape
    diag = isqrt(2*radius*radius) + 1
    return l-radius, b-radius, r+radius, t+radius, s-diag, z+diag, u-diag, v+diag


def _apart(a, b):
    return (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1] or
            a[5] < b[4] or b[5] < a[4] or a[7] < b[6] or b[7] < a[6])


class _Mask:
    """Cell ownership permits same-net junctions while retaining foreign keepouts."""

    def __init__(self, board, step, edge):
        w, h = board
        self.pitch = step
        self.cols = w//step + 1
        self.rows = h//step + 1
        self.size = self.rows * self.cols
        _require(self.size <= _MAX_GRID, "栅格过密")
        self.cells = array("H", [0]) * (2*self.size)
        self.limits = (edge, edge, w-edge, h-edge)
        for x, y, a, b in [(0, 0, edge, h), (w-edge, 0, w, h),
                           (0, 0, w, edge), (0, h-edge, w, h)]:
            self.block(0, 0, _shape((x, y, a, b)))

    def block(self, net, layer, shape):
        l, b, r, t, s, z, u, v = shape
        step, cols, cells = self.pitch, self.cols, self.cells
        for j in range(max(0, -(-b//step)), min(self.rows, t//step + 1)):
            y = j * step
            i = max(0, -(-max(l, s-y, u+y)//step))
            end = min(cols, min(r, z-y, v+y)//step + 1)
            if i >= end:
                continue
            for side in ((layer,) if layer else (1, 2)):
                k = (side-1)*self.size + j*cols
                for m in range(k+i, k+end):
                    cells[m] = net if net and cells[m] in (0, net) else 65535

    def decode(self, index):
        layer, pos = divmod(index, self.size)
        y, x = divmod(pos, self.cols)
        return x*self.pitch, y*self.pitch, layer+1


def _lead(a, b):
    x, y = a
    u, v = b
    d = min(abs(u-x), abs(v-y))
    if not d or abs(u-x) == abs(v-y):
        yield [a, b] if a != b else [a]
    else:
        i, j = d if x < u else -d, d if y < v else -d
        yield [a, (u-i, v-j), b]
        yield [a, (x+i, y+j), b]


def _metric(x, y):
    return 10*max(abs(x), abs(y)) + 4*min(abs(x), abs(y))


@dataclass
class _Quota:
    """Optional shared work bound and hard per-connection length for fresh-board retries."""

    pairs: int
    nodes: int
    length: int


def _walk(grid, holes, net, starts, ends, max_vias, budget, target, quota=None):
    """Weighted A* with a finite state budget. A search failure is not infeasibility."""
    step, cols, size = grid.pitch, grid.cols, grid.size
    cells, drills = grid.cells, holes.cells
    moves = [(dy*cols+dx, dx, dy, 14 if dx and dy else 10)
             for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1),
                            (1, 1), (-1, 1), (-1, -1), (1, -1))]
    tx, ty = target
    tx, ty = round(tx/step), round(ty/step)
    heap, seen, back = [], {}, {}
    hole_cost = 25 + 36000//step
    for index, path in starts.items():
        x, y, _ = grid.decode(index)
        cost = _metric(x-path[0][0], y-path[0][1])//step
        h = _metric(x//step-tx, y//step-ty)
        seen[index, 0] = cost
        heappush(heap, (cost + h*6//5, cost, index, 0, 0, 0))
    while heap and budget:
        _, cost, index, used, dx, dy = heappop(heap)
        key = index, used
        if cost != seen[key]:
            continue
        if quota is not None:
            _require(quota.nodes > 0, "布线复试节点预算耗尽")
            quota.nodes -= 1
        budget -= 1
        if index in ends:
            path = [index]
            while key in back:
                key = back[key]
                path.append(key[0])
            return path[::-1]
        y, x = divmod(index % size, cols)
        for delta, i, j, dist in moves:
            if not (0 <= x+i < cols and 0 <= y+j < grid.rows):
                continue
            pos = index + delta
            if cells[pos] not in (0, net):
                continue
            if (dx or dy) and dx*i + dy*j <= 0:
                continue
            value = cost + dist + (7 if (dx or dy) and (dx != i or dy != j) else 0)
            other = pos, used
            if value >= seen.get(other, 10**12):
                continue
            seen[other] = value
            back[other] = key
            h = _metric(x+i-tx, y+j-ty)
            heappush(heap, (value + h*6//5, value, pos, used, i, j))
        if used < max_vias and not drills[index]:
            pos = index + size if index < size else index - size
            value = cost + hole_cost
            other = pos, used+1
            if cells[pos] in (0, net) and value < seen.get(other, 10**12):
                h = _metric(x-tx, y-ty)
                seen[other] = value
                back[other] = key
                heappush(heap, (value + h*6//5, value, pos, used+1, 0, 0))
    return None


class _Router:
    def __init__(self, spec):
        fields(spec, "unit board edge gap pitch min_width via keepouts pads lines vias "
                     "connected jobs preferred budget".split())
        self.spec = spec
        self.board = _list(spec["board"], 2)
        self.step = spec["pitch"]
        self.gap = spec["gap"]
        self.edge = spec["edge"]
        self.dia, self.drill, ring, self.clear, self.spacing = _list(spec["via"], 5)
        _require(spec["unit"] == "um" and all(_size(n) for n in (
            *self.board, *spec["via"], self.step, self.gap, self.edge,
            spec["min_width"], spec["budget"])))
        _require(self.dia >= self.drill+2*ring and self.clear >= self.gap
                 and self.spacing >= self.dia+self.clear, "过孔或孔距约束冲突")
        self.net_ids = {}
        self.pads, self.parent = {}, {}
        self.features, self.masks = [], {}
        self.holes = _Mask(self.board, self.step, self.edge+(self.dia+1)//2)
        for box in _list(spec["keepouts"]):
            self.add(0, 0, _shape(_box(box)), 0)
        for row in _list(spec["pads"]):
            key, net, side, x, y, *box = _list(row, 9)
            string(key)
            l, b, r, t = _box(box)
            _require(key not in self.pads and type(side) is int and side in (0, 1, 2)
                     and self.inside(x, y) and l <= x <= r and b <= y <= t, "焊盘标识或坐标异常")
            if net is not None:
                string(net)
                self.net_ids.setdefault(net, len(self.net_ids)+1)
            self.pads[key] = (net, side, (x, y))
            self.parent[key] = key
            self.add(self.net_ids.get(net, 0), side, _shape(box), 0)
        _require(0 < len(self.net_ids) < 65535)
        for row in _list(spec["lines"]):
            name, side, width, x, y, u, v = _list(row, 7)
            string(name)
            _require(name in self.net_ids and type(side) is int and side in (1, 2)
                     and _size(width) and self.inside(x, y) and self.inside(u, v)
                     and (x, y) != (u, v), "存量铜线异常")
            self.line(row)
        for row in _list(spec["vias"]):
            name, x, y, dia, drill = _list(row, 5)
            string(name)
            _require(name in self.net_ids and self.inside(x, y) and _size(dia)
                     and _size(drill) and dia > drill, "存量孔异常")
            self.via(row)
        for group in _list(spec["connected"]):
            _require(_list(group))
            for key in group:
                string(key)
                _require(key in self.pads and self.pads[key][0] is not None
                         and self.pads[key][0] == self.pads[group[0]][0], "已连通组异网或未知")
                self.join(group[0], key)

    def inside(self, x, y):
        return type(x) is int and type(y) is int and 0 <= x <= self.board[0] and 0 <= y <= self.board[1]

    def root(self, key):
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def join(self, a, b):
        self.parent[self.root(b)] = self.root(a)

    def add(self, net, side, shape, radius, hole=False):
        dist = self.clear + (self.dia+1)//2 + radius
        if hole:
            dist = max(dist, self.spacing)
        self.holes.block(0, 0, _expand(shape, dist))
        obj = net, side, shape, radius, hole
        self.features.append(obj)
        for width, mask in self.masks.items():
            self.stamp(mask, width, obj)

    def stamp(self, mask, width, obj):
        net, side, shape, radius, hole = obj
        r = (width+1)//2 + radius + (self.clear if hole else self.gap)
        # A diagonal grid edge has squared half-length pitch²/2. If it grazes
        # an obstacle, at least one endpoint lies in this enlarged envelope.
        margin = isqrt(r*r + (self.step*self.step+1)//2) + 1
        mask.block(net, side, _expand(shape, margin))

    def line(self, row):
        name, side, width, x, y, u, v = row
        self.add(self.net_ids[name], side, _shape(_bounds(x, y, u, v), (x, y, u, v)),
                 (width+1)//2)

    def via(self, row):
        name, x, y, dia, _ = row
        self.add(self.net_ids[name], 0, _shape((x, y, x, y)), (dia+1)//2, True)

    def mask(self, width):
        if width not in self.masks:
            if len(self.masks) >= 6:
                self.masks.pop(next(iter(self.masks)))
            mask = _Mask(self.board, self.step, self.edge+(width+1)//2)
            for obj in self.features:
                self.stamp(mask, width, obj)
            self.masks[width] = mask
        return self.masks[width]

    def ports(self, key, grid, width):
        name, side, origin = self.pads[key]
        net = self.net_ids[name]
        x, y = origin
        step = self.step
        l, b, r, t = grid.limits
        if not (l < x < r and b < y < t):
            return {}
        span = 10*step
        window = _shape((x-span, y-span, x+span, y+span))
        nearby = []
        for owner, layer, shape, radius, hole in self.features:
            if owner != net:
                clearance = radius + (width+1)//2 + (self.clear if hole else self.gap)
                area = _expand(shape, clearance)
                if not _apart(area, window):
                    nearby.append((layer, area))
        result = {}
        for k in range(10):
            for i in range(-k, k+1):
                for j in range(-k, k+1):
                    if max(abs(i), abs(j)) != k:
                        continue
                    a, c = round(x/step)+i, round(y/step)+j
                    point = a*step, c*step
                    if not (l < point[0] < r and b < point[1] < t):
                        continue
                    for face in ((side,) if side else (1, 2)):
                        p = (face-1)*grid.size + c*grid.cols + a
                        if grid.cells[p] not in (0, net):
                            continue
                        for path in _lead(origin, point):
                            if all(_apart(_shape(_bounds(*u, *v), (*u, *v)), box)
                                   for u, v in zip(path, path[1:]) for layer, box in nearby
                                   if layer in (0, face)):
                                result[p] = path
                                break
            if len(result) >= 26 or (len(result) >= 6 and k*step >= 850):
                break
        return result

    def connect(self, a, b, width, vias, quota=None):
        if quota is not None:
            _require(quota.pairs > 0, "布线复试端点预算耗尽")
            quota.pairs -= 1
            x, y = self.pads[a][2]
            u, v = self.pads[b][2]
            if (x-u)**2 + (y-v)**2 > quota.length**2:
                return None
        grid = self.mask(width)
        name = self.pads[a][0]
        starts = self.ports(a, grid, width)
        ends = self.ports(b, grid, width)
        if not starts or not ends:
            return None
        walk = _walk(grid, self.holes, self.net_ids[name], starts, ends, vias,
                     self.spec["budget"], self.pads[b][2], quota)
        if not walk:
            return None
        x, y, layer = grid.decode(walk[0])
        points = [(*p, layer) for p in starts[walk[0]][:-1]]
        points.extend(map(grid.decode, walk))
        layer = points[-1][2]
        points.extend((*p, layer) for p in reversed(ends[walk[-1]][:-1]))
        path = []
        for x, y, layer in points:
            if len(path) > 1 and path[-1][2] == path[-2][2] == layer:
                u, v, _ = path[-1]
                i, j, _ = path[-2]
                if (u-i)*(y-v) == (v-j)*(x-u) and (u-i)*(x-u)+(v-j)*(y-v) > 0:
                    path.pop()
            path.append((x, y, layer))
        lines, holes = [], []
        for (x, y, layer), (u, v, other) in zip(path, path[1:]):
            if layer == other:
                lines.append([name, layer, width, x, y, u, v])
            else:
                if any((x-i)**2+(y-j)**2 < self.spacing**2 for _, i, j, *_ in holes):
                    return None
                holes.append([name, x, y, self.dia, self.drill])
        if not lines:
            return None
        # Reject before stamping. Other endpoint pairs in a multi-pad net
        # may still form a legal tree without this detour.
        if quota is not None and sum(isqrt((x-u)**2+(y-v)**2-1)+1
                                     for _, _, _, x, y, u, v in lines) > quota.length:
            return None
        for row in lines:
            self.line(row)
        for row in holes:
            self.via(row)
        self.join(a, b)
        return dict(a=a, b=b, width=width, lines=lines, vias=holes)


def _copper(existing, routes):
    """Disjoint maximal intervals per support line. Preserve different widths."""
    groups = defaultdict(list)
    for fresh, lines in ((False, existing), (True, (l for q in routes for l in q["lines"]))):
        for net, side, width, x, y, u, v in lines:
            if x == u:
                slope, offset, p, q = None, x, y, v
            else:
                # Old copper can have arbitrary slope. Only octilinear segments
                # can share a non-empty interval with any new one.
                if y != v and abs(x-u) != abs(y-v):
                    _require(not fresh)
                    continue
                slope = (v-y)//(u-x)
                offset, p, q = y-slope*x, x, u
            groups[net, side, slope, offset].append((min(p, q), max(p, q), width, fresh))
    result = []
    for (net, side, slope, offset), intervals in groups.items():
        if not any(row[3] for row in intervals):
            continue
        cuts = sorted({x for row in intervals for x in row[:2]})
        merged = []
        for start, end in zip(cuts, cuts[1:]):
            old = new = 0
            for l, r, w, fresh in intervals:
                if l <= start and end <= r:
                    if fresh:
                        new = max(new, w)
                    else:
                        old = max(old, w)
            if new <= old:
                continue
            if merged and merged[-1][0] == new and merged[-1][2] == start:
                merged[-1][2] = end
            else:
                merged.append([new, start, end])
        for width, a, b in merged:
            if slope is None:
                result.append([net, side, width, offset, a, offset, b])
            else:
                result.append([net, side, width, a, slope*a+offset, b, slope*b+offset])
    return result


def batch(spec, *, _quota=None):
    """Return only incremental geometry. Physical reconnection needs native review."""
    board = _Router(spec)
    rows, remaining, selected = [], {}, set()
    _require(_list(spec["jobs"]))
    priorities = defaultdict(dict)
    for pair in _list(spec["preferred"]):
        a, b = _list(pair, 2)
        string(a)
        string(b)
        _require(a != b and a in board.pads and b in board.pads and
                 board.pads[a][0] == board.pads[b][0], "优先端点无效")
        order = priorities[board.pads[a][0]]
        _require(frozenset(pair) not in order, "优先连接重复")
        order[frozenset(pair)] = len(order)
    for job in spec["jobs"]:
        name, widths, vias = _list(job, 3)
        string(name)
        _require(name in board.net_ids and name not in selected and
                 1 <= len(_list(widths)) <= 6 and all(_size(n) and n >= spec["min_width"]
                                                     for n in widths)
                 and widths == sorted(set(widths), reverse=True)
                 and type(vias) is int and 0 <= vias <= 6, "任务网络、线宽或孔数不符")
        selected.add(name)
        pads = [(k, p) for k, (n, layer, p) in board.pads.items() if n == name]
        _require(len(pads) <= 1000, "单网焊盘过多")
        order = priorities.get(name, {})
        pairs = [(order.get(frozenset((a, b)), len(order)), _metric(u-x, v-y), i, j)
                 for i, (a, (x, y)) in enumerate(pads)
                 for j, (b, (u, v)) in enumerate(pads[:i]) if board.root(a) != board.root(b)]
        for _, _, i, j in sorted(pairs):
            a, b = pads[i][0], pads[j][0]
            if board.root(a) == board.root(b):
                continue
            for width in widths:
                result = board.connect(a, b, width, vias, _quota)
                if result:
                    rows.append(result)
                    break
        groups = defaultdict(list)
        for key, _ in pads:
            groups[board.root(key)].append(key)
        if len(groups) > 1:
            remaining[name] = list(groups.values())
    _require(set(priorities) <= selected, "未选择优先连接所属网络")
    return dict(mode="offline", status="review_required", release_allowed=False, unit="um",
                input_sha256=digest(spec), routes=rows, remaining=remaining,
                lines=_copper(spec["lines"], rows), vias=[v for q in rows for v in q["vias"]],
                unselected=sorted(set(board.net_ids) - selected))
