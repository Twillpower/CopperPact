"""Bounded placement alternatives for crowded boards, always checked in the original frame."""
from . import pcb_place as place


def _choices(p, free, spec):
    """Count potential lattice points. Overlapping free rectangles give an upper bound."""
    a, b, c, d = p["box"]
    left, bottom, right, top = p.get("region", spec["board"])
    step = spec["grid"]
    x, y = place._center(p.get("region", spec["board"]))
    if "target" in p:
        x, y = (2*v for v in p["target"])
    tx, ty = x-a-c, y-b-d
    count, samples = 0, {}
    for l, low, r, high in free:
        lo = -((a-max(l, left))//step)*step
        hi = ((min(right, r)-c)//step)*step
        down = -((b-max(bottom, low))//step)*step
        up = ((min(top, high)-d)//step)*step
        if lo > hi or down > up:
            continue
        count += (1+(hi-lo)//step)*(1+(up-down)//step)
        for u in (lo, hi, max(lo, min(hi, tx//(2*step)*step))):
            for v in (down, up, max(down, min(up, ty//(2*step)*step))):
                offset = abs(2*u-tx)+abs(2*v-ty)
                interior = int(lo < u < hi)+int(down < v < up)
                # With no mechanical preference pack against a boundary first.
                score = (offset, interior) if "target" in p else (interior, offset)
                samples[u,v] = min(samples.get((u,v), score), score)
    return count, sorted(samples, key=lambda pt: (samples[pt], pt))[:12]


def alternatives(spec):
    """Backtrack on constrained parts first. Yield only complete, legal placements."""
    usable = place._validate(spec)
    parts = spec["parts"]
    if len(parts) > 96:
        return
    points, boxes, pending = {}, {}, []
    free = [usable]
    for block in spec["keepouts"]:
        free = place._cut(free, place._grow(block, spec["gap"]))
    for p in parts:
        if "fixed" not in p:
            pending.append(p)
            continue
        name = p["ref"]
        points[name] = p["fixed"]
        place._put(p, p["fixed"], spec, usable, boxes)
        free = place._cut(free, place._grow(boxes[name], spec["gap"]))

    work, states = 100000, 512

    def search(todo, space):
        nonlocal work, states
        if not todo:
            yield place.check(spec, points)
            return
        work -= len(space)*len(todo)
        if work < 0 or not space or len(space) > 256:
            return
        best = None
        for i, p in enumerate(todo):
            count, choices = _choices(p, space, spec)
            if not count:
                return
            score = count, -place._area(p["box"]), -len(p["nets"]), i
            if best is None or score < best[0]:
                best = score, choices
        (_, _, _, i), choices = best
        p = todo[i]
        ref = p["ref"]
        for point in choices:
            if states <= 0 or work < 0:
                return
            states -= 1
            points[ref] = list(point)
            region = place._grow(place._at(p, point), spec["gap"])
            yield from search(todo[:i]+todo[i+1:], place._cut(space, region))
            del points[ref]

    if pending:
        yield from search(pending, free)
