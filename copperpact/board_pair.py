"""One-corridor differential routing and shape-based checks, in micrometres."""

from math import floor, sqrt

from .contract import fields, string
from .pcb_rules import _line_gap


def _require(ok, message):
    if not ok:
        raise ValueError("差分对" + message)


def _requests(pads, rules):
    _require(type(rules) is dict, "规则无效")
    if "pairs" not in rules:
        return
    _require(all(type(rules.get(k)) is int and 0 < rules[k] <= 10**7
                 for k in ("width", "clearance")) and type(rules.get("widths", {})) is dict,
             "基准线宽、净距或分网线宽无效")
    _require(type(pads) is list and all(type(p) is list and len(p) == 9 for p in pads),
             "焊盘记录无效")
    items = rules["pairs"]
    _require(type(items) is list and 1 <= len(items) <= 32, "需要 1 至 32 项约束")
    used = set()
    for item in items:
        fields(item, ("nets", "gap", "parallel", "skew"))
        nets = item["nets"]
        _require(type(nets) is list and len(nets) == 2, "需要正负两个网络")
        for name in nets:
            string(name)
            _require(name not in used, "网络重复 " + name)
            used.add(name)
        _require(all(type(item[k]) is int and low <= item[k] <= 10**7
                     for k, low in (("gap", rules["clearance"]), ("parallel", 1), ("skew", 0))),
                 "耦合间距、长度或线长差无效")
        widths = [rules.get("widths", {}).get(n, rules["width"]) for n in nets]
        _require(all(type(w) is int and rules["width"] <= w <= 10**7 for w in widths)
                 and widths[0] == widths[1], "两线宽度不同或无效")
        terminals = [[p for p in pads if p[1] == n] for n in nets]
        _require(all(len(side) == 2 for side in terminals),
                 "每网须恰有两个顶面或贯穿焊盘 " + " / ".join(nets))
        for p in terminals[0]+terminals[1]:
            _require(all(type(v) is int and 0 <= v <= 10**7 for v in p[2:])
                     and p[2] in (0, 1) and p[5] <= p[3] <= p[7] and p[6] <= p[4] <= p[8]
                     and p[5] < p[7] and p[6] < p[8], "焊盘位置或层无效")
        yield item, widths[0], terminals


def _frame(terminals, width, vertical):
    # Local X always increases from the first station to the second.
    ends = [sorted((p[4], p[3], p[6], p[8]) if vertical else (p[3], p[4], p[5], p[7])
                   for p in row) for row in terminals]
    radius = (width+1)//2
    left = max(p[3] for p, q in ends) + radius
    right = min(q[2] for p, q in ends) - radius
    delta, other = (a[1]-b[1] for a, b in zip(*ends))
    if left < right and delta*other > 0:
        return ends, left, right, (-1 if delta > 0 else 1)


def _centres(ends, pitch, skew):
    """Candidate offsets at slope changes, balance points and skew boundaries."""
    (a, b), (c, d) = ends
    offsets = a[1], b[1], c[1]-pitch, d[1]-pitch
    anchors = sorted(set(offsets))
    choices = set(anchors)
    # A launch's longer transition switches at the midpoint of the two offsets.
    for l, r in zip(offsets[:2], offsets[2:]):
        choices.update(((l+r)//2, (l+r+1)//2))

    def difference(y):
        p, q, u, v = (abs(t-y) for t in offsets)
        return b[0]-a[0] - (d[0]-c[0]) + (sqrt(2)-1)*(p+q-u-v)

    for l, r in zip(anchors, anchors[1:]):
        start, stop = difference(l), difference(r)
        if start == stop:
            continue
        for goal in (-skew, 0, skew):
            if min(start, stop) <= goal <= max(start, stop):
                point = floor(l+(goal-start)*(r-l)/(stop-start))
                choices.update((point, point+1))
    return sorted(choices)


def _draw(name, width, ends, left, right, y, vertical):
    a, b = ends
    first, last = left+abs(y-a[1]), right-abs(y-b[1])
    if first >= last:
        return []
    points = [a[:2]]
    if y != a[1]:
        points.extend(((left, a[1]), (first, y)))
    if y != b[1]:
        points.extend(((last, y), (right, b[1])))
    points.append(b[:2])
    if vertical:
        points = [(v, u) for u, v in points]
    return [[name, 1, width, *p, *q] for p, q in zip(points, points[1:])]


def _trace(rows, ends, left, right, vertical):
    """Length and axial runs from the submitted edges, independent of generation."""
    edges = []
    for _, _, _, x, y, u, v in rows:
        a, b = ((y, x), (v, u)) if vertical else ((x, y), (u, v))
        edges.append((a, b) if a < b else (b, a))
    current, finish = (p[:2] for p in ends)
    runs = []
    for a, b in sorted(edges):
        dx, dy = b[0]-a[0], b[1]-a[1]
        _require(a == current and dx > 0 and abs(dy) in (0, dx), "存在断线、分支、回折或异常斜率")
        slope = dy//dx
        if runs and slope == runs[-1][2]:
            a = runs.pop()[0]
        runs.append((a, b, slope))
        current = b
    _require(current == finish and 1 <= len(runs) <= 5, "未连接目标焊盘或扇出次数超限")
    diagonal = 0
    for a, b, slope in runs:
        if slope:
            _require(left <= a[0] and b[0] <= right, "过渡段侵入焊盘出口")
            diagonal += b[0]-a[0]
    _require(all(not (a[2] and b[2]) for a, b in zip(runs, runs[1:])), "不能连续折返")
    axial = finish[0]-ends[0][0]-diagonal
    return runs, axial, diagonal


def _measure(item, width, frame, vertical, paths, clearance):
    ends, left, right, sign = frame
    (p, a, u), (q, b, v) = (_trace(rows, row, left, right, vertical)
                             for rows, row in zip(paths, ends))
    # Compare |a-b + sqrt(2)*(u-v)| to the integer budget without rounding.
    base, diagonal = (a-b, u-v) if u >= v else (b-a, v-u)
    limit = item["skew"]
    _require(limit >= base and max(0, -limit-base)**2 <= 2*diagonal**2 <= (limit-base)**2,
             "超过线长差上限")
    _require(all(_line_gap(i, j, k, l) >= width+clearance
                 for i, j, _ in p for k, l, _ in q), "两线净距不足")
    coupled = []
    for i, (start, end, slope) in enumerate(p):
        if slope or max(i, len(p)-i-1) > 2:
            continue
        for j, (other, stop, turn) in enumerate(q):
            if turn or max(j, len(q)-j-1) > 2:
                continue
            if other[1]-start[1] != sign*(width+item["gap"]):
                continue
            x = max(left, start[0], other[0])
            z = min(right, end[0], stop[0])
            y, t = sorted((start[1], other[1]))
            coupled.append((z-x, [y, x, t, z] if vertical else [x, y, z, t]))
    parallel, corridor = max(coupled, default=(0, None))
    _require(parallel >= item["parallel"], "目标间距的连续平行段不足")
    lengths = [round(i+j*sqrt(2), 6) for i, j in ((a, u), (b, v))]
    return dict(nets=item["nets"][:], width=width, gap=item["gap"], lengths=lengths,
                skew=round(abs(base+diagonal*sqrt(2)), 6), parallel=parallel,
                axis="y" if vertical else "x", corridor=corridor)


def propose(pads, rules):
    """Generate top-layer pairs first. Other nets must route around these strokes."""
    result = []
    for item, width, terminals in _requests(pads, rules):
        best = None
        for vertical in (False, True):
            frame = _frame(terminals, width, vertical)
            if not frame:
                continue
            ends, left, right, sign = frame
            pitch = sign*(width+item["gap"])
            for centre in _centres(ends, pitch, item["skew"]):
                paths = [_draw(name, width, row, left, right, centre+i*pitch, vertical)
                         for i, (name, row) in enumerate(zip(item["nets"], ends))]
                if not all(paths):
                    continue
                try:
                    score = _measure(item, width, frame, vertical, paths, rules["clearance"])
                except ValueError:
                    continue
                rank = (-score["parallel"], score["skew"], sum(score["lengths"]), sum(map(len, paths)))
                if best is None or rank < best[0]:
                    best = rank, paths
        _require(best, "没有满足间距、线长差与平行长度的直通走廊 " + " / ".join(item["nets"]))
        for rows in best[1]:
            result.extend(rows)
    return result


def verify(pads, rules, lines, vias):
    """Rebuild both paths without invoking the planner. Whole-board checks are separate."""
    reports = []
    if type(rules) is dict and "pairs" in rules:
        _require(all(type(rows) is list and all(type(row) is list and len(row) == size for row in rows)
                     for rows, size in ((lines, 7), (vias, 5))), "走线或过孔记录无效")
    for item, width, terminals in _requests(pads, rules):
        _require(not any(row[0] in item["nets"] for row in vias), "不能换层或含过孔")
        paths = [[row for row in lines if row[0] == name] for name in item["nets"]]
        _require(all(all(type(v) is int and 0 <= v <= 10**7 for v in row[1:])
                     and row[1] == 1 and row[2] == width for path in paths for row in path),
                 "板层或线宽不符")
        failures = []
        for vertical in (False, True):
            frame = _frame(terminals, width, vertical)
            if frame:
                try:
                    reports.append(_measure(item, width, frame, vertical, paths, rules["clearance"]))
                    break
                except ValueError as exc:
                    failures.append(str(exc))
        else:
            raise ValueError(failures[0] if failures else "差分对焊盘无直通走廊或线序交叉")
    return reports
