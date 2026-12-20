"""Conservative rectangular land and mask fitting in local micrometres."""
from itertools import combinations


def _require(ok):
    if not ok:
        raise ValueError("invalid land or manufacturing constraints")


def _natural(v):
    return type(v) is int and v >= 0


def _gap_squared(a, b, expansion):
    return sum(max(0, a[i]-b[i+2]-expansion, b[i]-a[i+2]-expansion)**2
               for i in (0, 1))


def fit(lands, constraints):
    """Extend inward with fixed toes. Never return partial edits on rejection."""
    _require(type(lands) is dict and lands and all(type(k) is str and k.strip() for k in lands))
    _require(type(constraints) is dict and
             set(constraints) == {"offset", "heel", "toe", "limit", "copper", "web", "expansion"})
    c = constraints
    _require(all(_natural(v) for k, v in c.items() if k != "expansion") and c["copper"] and c["web"])
    options = c["expansion"]
    _require(type(options) is list and options and all(map(_natural, options)))
    options = sorted(set(options), reverse=True)
    offset = c["offset"]
    rejected = dict(status="rejected", changes={}, release_allowed=False)
    margins = {}
    for key in sorted(lands):
        row = lands[key]
        _require(type(row) is dict and set(row) == {"box", "outward", "heel", "toe"})
        box, normal = row["box"], row["outward"]
        _require(type(box) is list and len(box) == 4 and all(type(x) is int for x in box)
                 and box[0] < box[2] and box[1] < box[3])
        _require(type(normal) is list and len(normal) == 2 and all(type(x) is int for x in normal)
                 and sum(map(abs, normal)) == 1)
        _require(type(row["heel"]) is int and type(row["toe"]) is int and row["heel"] < row["toe"])
        axis = 0 if normal[0] else 1
        sign = normal[axis]
        inner = axis if sign > 0 else axis+2
        outer = (inner+2) % 4
        margins[key] = (row["heel"]-sign*box[inner]-offset,
                        sign*box[outer]-row["toe"]-offset, inner, sign)
    delta = max(0, c["heel"]-min(v[0] for v in margins.values()))
    if delta > c["limit"] or min(v[1] for v in margins.values()) < c["toe"]:
        return rejected
    edits = {}
    for k, (heel, toe, i, sign) in margins.items():
        box = lands[k]["box"].copy()
        box[i] -= sign * delta
        edits[k] = dict(box=box, heel=heel+delta, toe=toe, expansion=options[0])
    for a, b in combinations(edits.values(), 2):
        if _gap_squared(a["box"], b["box"], 0) < c["copper"]**2:
            return rejected
        for size in options:
            if _gap_squared(a["box"], b["box"], 2*size) >= c["web"]**2:
                a["expansion"] = min(a["expansion"], size)
                b["expansion"] = min(b["expansion"], size)
                break
        else:
            return rejected
    return dict(status="review_required", extension=delta, changes=edits, release_allowed=False)


def paste_plan(lands, fills, tolerance, bridge):
    """Register an approved rectangular paste group before proposing replacements."""
    from .pcb_cam import register

    def rectangle(box):
        _require(type(box) is list and len(box) == 4 and all(type(x) is int for x in box)
                 and box[0] < box[2] and box[1] < box[3])

    def inside(box, safe):
        return all(safe[i] <= box[i] and box[i+2] <= safe[i+2] for i in (0, 1))

    def overlaps(box, land):
        return all(max(box[i], land[i]) < min(box[i+2], land[i+2]) for i in (0, 1))

    _require(_natural(tolerance) and _natural(bridge) and bridge)
    for group in (lands, fills):
        _require(type(group) is dict and all(type(k) is str and k.strip() for k in group))
    _require(lands)
    rejected = dict(status="rejected", changes={}, release_allowed=False)
    apertures = []
    valid = True
    for land in lands.values():
        _require(type(land) is dict and set(land) == {"previous", "box", "safe", "openings"})
        for field in ("previous", "box", "safe"):
            rectangle(land[field])
        _require(type(land["openings"]) is list and land["openings"])
        for box in land["openings"]:
            rectangle(box)
            valid &= inside(box, land["safe"]) and overlaps(box, land["box"])
            apertures.append(box)
    for item in fills.values():
        _require(type(item) is dict and set(item) == {"box", "locked"}
                 and type(item["locked"]) is bool)
        rectangle(item["box"])
        valid &= not item["locked"]
    ids = list(fills)
    matches = register({k: v["previous"] for k, v in lands.items()},
                       [fills[k]["box"] for k in ids], tolerance)
    if not valid or not matches["consistent"]:
        return rejected
    ordered = sorted(apertures)
    for i, box in enumerate(ordered):
        for j in range(i+1, len(ordered)):
            other = ordered[j]
            if other[0] - box[2] >= bridge:
                break
            if _gap_squared(box, other, 0) < bridge**2:
                return rejected
    edits = {ids[index]: dict(land=k, openings=[q.copy() for q in lands[k]["openings"]])
             for k, index in matches["matches"].items()}
    return dict(status="review_required", changes=edits, release_allowed=False)


def notched_opening(box, inward, *, reserve, area, slot, corner, minimum, tolerance, locked):
    """Fit a single centred notch in a rectangular mask window, in integer µm."""
    _require(type(box) is list and len(box) == 4 and all(type(t) is int for t in box)
             and box[0] < box[2] and box[1] < box[3])
    _require(type(inward) is list and len(inward) == 2 and all(type(t) is int for t in inward)
             and sum(map(abs, inward)) == 1)
    _require(type(locked) is bool and _natural(reserve) and _natural(tolerance))
    _require(all(_natural(t) and t for t in (area, slot, corner, minimum)))
    reject = dict(status="rejected", path=[], release_allowed=False)
    dx, dy = inward
    # Local x follows the cut. Local y is its left normal.
    x0, y0 = [box[i] + reserve if sign > 0 else box[i+2] - reserve
              for i, sign in enumerate((dx-dy, dy+dx))]
    w, h = (box[i+2] - box[i] - 2*reserve for i in ((0, 1) if dx else (1, 0)))
    lo = (h - slot) // 2
    hi = lo + slot
    if locked or min(slot, lo-corner, (w-corner)//2) < minimum or w <= 2*corner:
        return reject
    # Four corner triangles remove two squares. Round to nearest feasible cut.
    blank = w*h - 2*corner**2
    depth = min(w-corner-minimum, max(minimum, (blank-area + slot//2)//slot))
    actual = blank - slot*depth
    if abs(actual - area) > tolerance:
        return reject
    c = corner
    local = [(c, 0), (w-c, 0), (w, c), (w, h-c), (w-c, h), (c, h),
             (0, h-c), (0, hi), (depth, hi), (depth, lo), (0, lo), (0, c), (c, 0)]
    path = [[x0 + dx*x - dy*y, y0 + dy*x + dx*y] for x, y in local]
    return dict(status="review_required", path=path, depth=depth, area=actual,
                release_allowed=False)
