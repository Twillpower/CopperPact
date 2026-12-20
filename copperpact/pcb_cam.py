"""Geometry helpers for plane review and stencil screening. No file I/O."""
from math import isfinite


def _integer(value, minimum):
    if type(value) is not int or not minimum <= value <= 100_000_000:
        raise ValueError("invalid micrometre value")
    return value


def corridor(segments, margin, step):
    """Enclose straight segments in outward-rounded boxes, in micrometres."""
    _integer(margin, 1)
    _integer(step, 1)
    if not isinstance(segments, list) or not segments:
        raise ValueError("expected line segments")
    boxes = []
    for segment in segments:
        if not isinstance(segment, (tuple, list)) or len(segment) != 4:
            raise ValueError("expected x1, y1, x2, y2")
        x, y, u, v = (_integer(a, -100_000_000) for a in segment)
        length = max(abs(u - x), abs(v - y))
        count = (length + step - 1) // step
        if not length or len(boxes) + count > 100_000:
            raise ValueError("degenerate segment or too many intervals")
        if (x, y) > (u, v):
            x, y, u, v = u, v, x, y
        for i in range(count):
            low, high = [], []
            for a, b in ((x, u), (y, v)):
                p = a * count + (b - a) * i
                q = p + b - a
                low.append(min(p, q) // count - margin)
                high.append(-(-max(p, q) // count) + margin)
            boxes.append(low + high)
    return boxes


def _positive(number):
    if type(number) not in (float, int) or not 0 < number <= 1e18 or not isfinite(number):
        raise ValueError("expected positive finite dimension or ratio")
    return number


def windows(box, rows, columns, bridge, inset):
    """Return a symmetric rectangular print proposal within a copper land."""
    if not isinstance(box, (tuple, list)) or len(box) != 4:
        raise ValueError("expected rectangular bounds")
    x, y, u, v = (_integer(a, -100_000_000) for a in box)
    _integer(bridge, 1)
    _integer(inset, 0)
    if _integer(rows, 1) * _integer(columns, 1) > 10_000:
        raise ValueError("too many apertures")

    def axis(a, b, count):
        width, spare = divmod(b - a - 2 * inset - (count - 1) * bridge, count)
        if width < 1:
            raise ValueError("aperture cannot fit")
        start = a + inset + spare // 2
        return [(p, p + width) for p in range(start, start + count * (width + bridge),
                                              width + bridge)]

    xs, ys = axis(x, u, columns), axis(y, v, rows)
    boxes = [[a, b, c, e] for b, e in ys for a, c in xs]
    area = sum((c - a) * (e - b) for a, b, c, e in boxes)
    return {"boxes": boxes, "coverage": area / ((u - x) * (v - y)), "release_allowed": False}


def register(expected, observed, tolerance):
    """Require an unambiguous one-to-one match in a common coordinate frame."""
    _integer(tolerance, 0)
    if not isinstance(expected, dict) or not expected or not isinstance(observed, list):
        raise ValueError("missing registration data")
    if any(not isinstance(k, str) or not k.strip() for k in expected):
        raise ValueError("invalid identifier")
    dimension = None
    for row in [*expected.values(), *observed]:
        if not isinstance(row, (list, tuple)) or not row or dimension not in (None, len(row)):
            raise ValueError("inconsistent dimensions")
        dimension = len(row)
        for value in row:
            _integer(value, -100_000_000)
    from bisect import bisect_left, bisect_right
    order = sorted((row[0], i) for i, row in enumerate(observed))
    starts = [a for a, _ in order]
    matches, missing, ambiguous = {}, [], set()
    owners = {}
    for name, row in expected.items():
        lo = bisect_left(starts, row[0] - tolerance)
        hi = bisect_right(starts, row[0] + tolerance)
        choices = [i for _, i in order[lo:hi]
                   if all(abs(a - b) <= tolerance for a, b in zip(row, observed[i]))]
        if not choices:
            missing.append(name)
        elif len(choices) > 1:
            ambiguous.add(name)
        else:
            index = choices[0]
            if index in owners:
                ambiguous.update((name, owners[index]))
            owners[index] = name
            matches[name] = index
    for name in ambiguous:
        matches.pop(name, None)
    extra = sorted(set(range(len(observed))) - set(matches.values()))
    return {"matches": matches, "missing": sorted(missing), "ambiguous": sorted(ambiguous),
            "extra": extra, "consistent": not (missing or ambiguous or extra),
            "release_allowed": False}


def _intervals(rows, length, named):
    if not isinstance(rows, list):
        raise ValueError("missing projection list")
    result = []
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != (3 if named else 2):
            raise ValueError("invalid projection")
        a, b = sorted(_integer(x, 0) for x in row[:2])
        if b > length or a == b:
            raise ValueError("empty or out-of-range interval")
        label = row[2] if named else None
        if named and (not isinstance(label, str) or not label.strip()):
            raise ValueError("missing copper region")
        result.append((a, b, label))
    return sorted(result)


def reference_spans(length, copper, relief):
    """Review adjacent copper on one connected, unbranched, single-layer path."""
    _integer(length, 1)
    gaps, changes = [], []
    end, previous = 0, None
    for a, b, name in _intervals(copper, length, True):
        if previous is not None and previous != name:
            if a < end:
                raise ValueError("conflicting copper regions")
            changes.append([end, a, previous, name])
        if a > end:
            gaps.append([end, a])
        end, previous = max(end, b), name
    if end < length:
        gaps.append([end, length])

    # Subtract the union of local clearances only from already measured gaps.
    clearances = _intervals(relief, length, False)
    other, i = [], 0
    for start, stop in gaps:
        while i < len(clearances) and clearances[i][0] < stop:
            a, b, _ = clearances[i]
            if a > start:
                other.append([start, a])
            start = max(start, b)
            if b > stop:
                break
            i += 1
        if start < stop:
            other.append([start, stop])
    total = sum(b - a for a, b in gaps)
    remaining = sum(b - a for a, b in other)
    return dict(gaps=gaps, gap_um=total, relief_um=total - remaining,
                other=other, other_um=remaining, transitions=changes, release_allowed=False)


def reference_chains(segments):
    """Join one layer of a single net at degree-two nodes before measuring gaps."""
    if not isinstance(segments, dict) or not segments:
        raise ValueError("missing route segments")
    adjacency, edges = {}, set()
    for key, row in segments.items():
        if not isinstance(row, dict) or set(row) != {"start", "end", "length", "copper", "relief"}:
            raise ValueError("incomplete segment")
        a, b = row["start"], row["end"]
        if not all(isinstance(v, str) and v.strip() for v in (key, a, b)):
            raise ValueError("missing segment or node identifier")
        edge = tuple(sorted((a, b)))
        if a == b or edge in edges:
            raise ValueError("self-loop or duplicate edge")
        edges.add(edge)
        for node in edge:
            adjacency.setdefault(node, []).append(key)

    used, chains = set(), []
    branches = {v: set() for v, keys in adjacency.items() if len(keys) > 2}

    def follow(first, key):
        node, offset = first, 0
        copper, relief, steps = [], [], []
        while key not in used:
            used.add(key)
            row = segments[key]
            length = _integer(row["length"], 1)
            reverse = node == row["end"]
            steps.append([key, reverse])
            for items, target, named in ((row["copper"], copper, True), (row["relief"], relief, False)):
                for a, b, label in _intervals(items, length, named):
                    if reverse:
                        a, b = length - b, length - a
                    interval = [offset + a, offset + b]
                    target.append(interval + [label] if named else interval)
            offset += length
            node = row["start"] if reverse else row["end"]
            if len(adjacency[node]) != 2:
                break
            left, right = adjacency[node]
            key = right if key == left else left
        report = reference_spans(offset, copper, relief)
        if copper:
            head = min(copper)
            tail = max(copper, key=lambda interval: interval[1])
            if first == node and head[2] != tail[2]:
                # The final transition wraps across the chain origin.
                report["transitions"].append([tail[1], offset + head[0], tail[2], head[2]])
            for v, interval in ((first, head), (node, tail)):
                if v in branches:
                    branches[v].add(interval[2])
        chains.append(dict(start=first, end=node, steps=steps, length=offset, report=report))

    # Start with terminals and junctions. Only closed rings remain on pass two.
    for node in sorted(adjacency, key=lambda v: (len(adjacency[v]) == 2, v)):
        for key in sorted(adjacency[node]):
            if key not in used:
                follow(node, key)
    return dict(chains=chains, branches={n: sorted(s) for n, s in branches.items()},
                release_allowed=False)


def registration_budget(margins, offset, growth):
    """Apply radial registration and one-sided aperture tolerances in micrometres."""
    allowance = _integer(offset, 0) + _integer(growth, 0)
    if not isinstance(margins, dict) or not margins:
        raise ValueError("missing aperture margins")
    result = {}
    for name, margin in margins.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("missing aperture identifier")
        result[name] = _integer(margin, -100_000_000) - allowance
    return dict(residual_um=result, outside=sorted(k for k, x in result.items() if x < 0),
                boundary=sorted(k for k, x in result.items() if x == 0), release_allowed=False)


def stencil(openings, thickness, minimum):
    """Evaluate area ratio per actual aperture, including split windows."""
    _integer(thickness, 1)
    _positive(minimum)
    if not isinstance(openings, dict) or not openings:
        raise ValueError("missing apertures")
    ratios = {}
    for name, item in openings.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("missing aperture identifier")
        if not isinstance(item, dict) or set(item) != {"area", "perimeter"}:
            raise ValueError("expected area and perimeter")
        area = _positive(item["area"])
        perimeter = _positive(item["perimeter"])
        ratio = area / perimeter / thickness
        if not isfinite(ratio):
            raise ValueError("ratio out of range")
        ratios[name] = ratio
    return {"thickness_um": thickness, "minimum": minimum, "ratios": ratios,
            "below": sorted(k for k, value in ratios.items() if value < minimum),
            "release_allowed": False}


def passage(segment, voids, margin, travel):
    """Find the nearest integer normal shift outside projected circular voids."""
    from math import ceil, floor, hypot, sqrt

    if not isinstance(segment, (tuple, list)) or len(segment) != 4 or type(voids) is not dict:
        raise ValueError("expected a segment and named circular voids")
    x, y, u, v = (_integer(a, -100_000_000) for a in segment)
    dx, dy = u - x, v - y
    length = hypot(dx, dy)
    if not length:
        raise ValueError("degenerate segment")
    _integer(travel, 0)
    _integer(margin, 0)
    intervals, blockers = [], []
    for name, hole in voids.items():
        if (type(name) is not str or not name.strip() or
                not isinstance(hole, (tuple, list)) or len(hole) != 3):
            raise ValueError("expected a named circular void")
        a, b = (_integer(q, -100_000_000) for q in hole[:2])
        r = _integer(hole[2], 1) + margin
        along = ((a-x)*dx + (b-y)*dy) / length
        normal = ((b-y)*dx - (a-x)*dy) / length
        # A void beyond either end can still touch the shifted end cap.
        over = max(-along, along-length, 0)
        if over > r + 1e-7:
            continue
        half = sqrt(max(0, (r-over)*(r+over)))
        lo, hi = ceil(normal-half-1e-7), floor(normal+half+1e-7)
        if lo <= 0 <= hi:
            blockers.append(name)
        if lo <= hi:
            intervals.append((lo, hi))
    left = right = 0
    for lo, hi in sorted(intervals):
        if lo <= right <= hi:
            right = hi + 1
    for lo, hi in sorted(intervals, reverse=True):
        if lo <= left <= hi:
            left = lo - 1
    shift = min((left, right), key=abs)
    return dict(shift_um=shift if abs(shift) <= travel else None,
                blockers=sorted(blockers), release_allowed=False)


def rounded_window(size, mask, radius, divisions, *, offset, cut, thickness, minimum, locked):
    """Check a centred faceted aperture after parallel edge offsets, in µm."""
    from math import cos, sin, pi, tan, dist, fsum

    for pair in (size, mask):
        if type(pair) is not list or len(pair) != 2:
            raise ValueError("expected width and height")
        for x in pair:
            if _positive(x) > 100_000_000:
                raise ValueError("invalid aperture dimension")
    if _integer(divisions, 1) > 64 or type(locked) is not bool:
        raise ValueError("invalid aperture options")
    _positive(thickness)
    _positive(minimum)
    _integer(radius, 0)
    _integer(offset, 0)
    _integer(cut, 0)
    w, h = size
    residual = min((a-b)/2 for a, b in zip(mask, size)) - offset - cut
    rejected = dict(status="rejected", path=[], release_allowed=False)
    if locked or residual <= 0 or min(w, h) <= 2*max(radius, cut):
        return rejected
    if radius:
        step = pi / (2*divisions)
        # Each edge loses cut*tan(turn/2) at each adjacent vertex.
        t = tan(step/4)
        if (min(w, h)-2*radius <= 2*cut*t or
                2*radius*sin(step/2) <= 2*cut*tan(step/2)):
            return rejected
        curvature = 8*t + 4*(divisions-1)*tan(step/2)
        points = []
        for i, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
            for j in range(divisions+1):
                angle = i*pi/2 + j*step
                points.append([sx*(w/2-radius) + radius*cos(angle),
                               sy*(h/2-radius) + radius*sin(angle)])
    else:
        curvature = 4
        points = [[w/2, h/2], [-w/2, h/2], [-w/2, -h/2], [w/2, -h/2]]
    points.append(points[0].copy())
    perimeter = fsum(dist(a, b) for a, b in zip(points, points[1:]))
    area = fsum(x*v-y*u for (x, y), (u, v) in zip(points, points[1:])) / 2
    inner = area - cut*perimeter + cut**2*curvature
    wall = (perimeter - 2*cut*curvature)*thickness
    if wall <= 0 or inner < minimum*wall:
        return rejected
    return dict(status="review_required", path=points, area=area, ratio=inner/wall,
                margin_um=residual, release_allowed=False)


def via_sites(center, corridors, travel, step, *, locked):
    """Grid sites strictly outside finite clearance corridors, nearest first."""
    if not isinstance(center, (list, tuple)) or len(center) != 2 or type(locked) is not bool:
        raise ValueError("invalid via")
    x, y = (_integer(v, -100_000_000) for v in center)
    steps = _integer(travel, 0) // _integer(step, 1)
    if steps > 128 or type(corridors) is not dict:
        raise ValueError("invalid search")
    nearby = []
    for name, row in corridors.items():
        if (not isinstance(name, str) or not name.strip() or
                not isinstance(row, (tuple, list)) or len(row) != 5):
            raise ValueError("invalid corridor")
        a, b, c, d = (_integer(v, -100_000_000) for v in row[:4])
        r = _integer(row[-1], 1)
        if (min(a, c)-travel-r <= x <= max(a, c)+travel+r and
                min(b, d)-travel-r <= y <= max(b, d)+travel+r):
            nearby.append((a, b, c-a, d-b, (c-a)**2 + (d-b)**2, r*r))

    def clear(u, v):
        for a, b, dx, dy, length2, radius2 in nearby:
            i, j = u-a, v-b
            dot = i*dx + j*dy
            if dot <= 0:
                hit = i*i + j*j <= radius2
            elif dot >= length2:
                hit = (i-dx)**2 + (j-dy)**2 <= radius2
            else:
                hit = (i*dy - j*dx)**2 <= radius2*length2
            if hit:
                return False
        return True

    sites = []
    if not locked:
        offsets = range(-step*steps, step*steps + 1, step)
        for i in offsets:
            for j in offsets:
                distance2 = i*i + j*j
                u, v = x+i, y+j
                if distance2 <= travel**2 and max(abs(u), abs(v)) <= 100_000_000 and clear(u, v):
                    sites.append((distance2, u, v))
    return dict(sites=[[u, v] for _, u, v in sorted(sites)], release_allowed=False)
