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
