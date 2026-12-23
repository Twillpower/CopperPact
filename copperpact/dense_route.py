"""Optional, bounded rerouting of an empty board. All final checks stay with the caller."""

from collections import defaultdict

from . import board_signal, pcb_batch
from .contract import fields


def _pitches(spec):
    """Refine the sampling grid only as far as the existing mask size cap permits."""
    w, h = spec["board"]
    step = spec["pitch"]

    def fits(pitch):
        return (w//pitch+1)*(h//pitch+1) <= pcb_batch._MAX_GRID

    if type(step) is not int or not 0 < step <= 10**7 or not fits(step):
        raise ValueError("布线复试栅格无效或过密")
    low, high = 1, step
    while low < high:
        mid = (low+high)//2
        if fits(mid):
            high = mid
        else:
            low = mid+1
    # The last non-dyadic grid can sample lanes missed by successive halvings.
    return [max(low, step//scale) for scale in (2, 2, 4, 3)]


def _promote(order, blocked, boxes, margin):
    """Move blocked jobs before earlier jobs sharing their routing region."""
    before = defaultdict(list)
    for i, name in enumerate(order):
        if name not in blocked:
            continue
        l, b, r, t = boxes[name]
        for other in order[:i]:
            if other in blocked:
                continue
            x, y, u, v = boxes[other]
            if x <= r+margin and y <= t+margin and l <= u+margin and b <= v+margin:
                before[other].append(name)
                break
    moved = {n for names in before.values() for n in names}
    return [n for name in order if name not in moved for n in (*before[name], name)]


def route(spec, rules, initial, verify):
    """Return the first independently verified solution, never partial copper."""
    fields(spec, "unit board edge gap pitch min_width via keepouts pads budget".split())
    failure = ValueError("原布线未通过")
    if initial is not None:
        try:
            lines, vias = initial(spec, rules)
            verify(lines, vias)
            return lines, vias
        except ValueError as exc:
            failure = exc

    points = defaultdict(list)
    for _, net, _, x, y, *_ in spec["pads"]:
        if net is not None:
            points[net].append((x, y))
    if not points or any(len(rows) < 2 for rows in points.values()):
        raise failure
    boxes = {n: [f(axis) for f in (min, max) for axis in zip(*rows)]
             for n, rows in points.items()}
    widths = {n: rules.get("widths", {}).get(n, rules["width"]) for n in points}
    bridges = 2 if rules["bridge"] else 0
    margin = max(widths.values()) + spec["gap"] + spec["pitch"]
    if bridges:
        margin += spec["via"][0] + spec["via"][3]

    def priority(n):
        l, b, r, t = boxes[n]
        return -widths[n], len(points[n]), -(r-l+t-b)

    # Stable ties use pad order. Net names and component identifiers have no vote.
    order = sorted(points, key=priority)
    quota = pcb_batch._Quota(pairs=1024, nodes=240000, length=rules["limit"])
    if sum(len(rows)-1 for rows in points.values()) > quota.pairs:
        raise ValueError(f"布线复试端点预算不足 · {failure}") from failure
    tried = set()
    for i, pitch in enumerate(_pitches(spec)):
        key = pitch, tuple(order), i % 2
        if key in tried:
            continue
        tried.add(key)
        pads = spec["pads"][::-1] if i % 2 else spec["pads"]
        jobs = [[n, [widths[n]], bridges] for n in order]
        trial = dict(spec, pitch=pitch, pads=pads, jobs=jobs, lines=[], vias=[],
                     connected=[], preferred=[])
        result = board_signal.batch(trial, rules, quota=quota)
        if result["unselected"]:
            raise ValueError("布线复试遗漏网络")
        blocked = result["remaining"]
        if blocked:
            failure = ValueError("仍未布通或超出长度限制 " + "、".join(blocked))
            order = _promote(order, blocked, boxes, margin)
            continue
        try:
            verify(result["lines"], result["vias"])
        except ValueError as exc:
            failure = exc
            order.reverse()
            continue
        return result["lines"], result["vias"]
    raise ValueError(f"{len(tried)} 次布线复试均未通过 · {failure}") from failure
