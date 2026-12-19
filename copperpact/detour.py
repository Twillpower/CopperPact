"""Bounded orthogonal routing for one terminal between fixed obstacles."""
from heapq import heappop, heappush
from itertools import count


STEP = 5
TURN = 4 * STEP  # Match the trade-off used for new schematic wires.
MAX_STATES = 100_000  # Shared by all alternatives for one terminal.


def _point(p):
    return (isinstance(p, tuple) and len(p) == 2
            and all(type(x) is int and x % STEP == 0 for x in p))


def _distance(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def path(start, goal, first, last, blocked, box, *, through=None):
    """Return endpoints and bends on a simple 5-unit path in an inclusive box.

    first points away from start. last points into goal or is None. An optional
    anchor must lie on the path, but need not be a bend. No cell, including
    an endpoint, is implicitly removed from blocked.
    """
    for d in (first,) if last is None else (first, last):
        if (not isinstance(d, tuple) or len(d) != 2 or any(type(x) is not int for x in d)
                or abs(d[0]) + abs(d[1]) != 1):
            raise ValueError("局部引线方向须为正交单位向量")
    if not isinstance(box, (list, tuple)) or len(box) != 4 or any(type(n) is not int for n in box):
        raise ValueError("局部引线边界无效")
    left, bottom, right, top = box
    if not isinstance(blocked, (set, frozenset)) or not all(map(_point, blocked)):
        raise ValueError("障碍必须是 5 单位格点集合")

    def free(p):
        return left <= p[0] <= right and bottom <= p[1] <= top and p not in blocked

    required = (start, goal) if through is None else (start, through, goal)
    if start == goal or not all(_point(p) and free(p) for p in required):
        raise ValueError("局部引线端点或网标重合、偏离格点、越界或被阻挡")
    if through in (start, goal):
        through = None

    serial = count()
    visits = 0
    candidates = []
    tried = set()

    def search(bans):
        """A* tracks the incoming direction and which side of the anchor we are on."""
        nonlocal visits
        if bans in tried:
            return
        tried.add(bans)
        initial = (start, first, through is None)
        best = {initial: (0, 0)}
        parent = {initial: None}
        queue = [(0, 0, 0, next(serial), initial)]
        while queue:
            estimate, turns, remaining, _, state = heappop(queue)
            cost = estimate - remaining
            if best[state] != (cost, turns):
                continue
            visits += 1
            if visits > MAX_STATES:
                raise ValueError("局部寻路超过搜索上限，未确认安全路径")
            p, direction, passed = state
            if p == goal:
                route = []
                while state is not None:
                    route.append(state[0])
                    state = parent[state]
                heappush(candidates, (cost, turns, next(serial), route[::-1], bans))
                return
            x, y = direction
            directions = (first,) if p == start else (direction, (-y, x), (y, -x))
            for d in directions:
                q = (p[0] + STEP*d[0], p[1] + STEP*d[1])
                if not free(q) or q == start or q in bans[passed] or (passed and q == through):
                    continue
                if q == goal and (not passed or (last is not None and d != last)):
                    continue
                seen = passed or q == through
                child = (q, d, seen)
                bend = d != direction
                score = cost + STEP + TURN*bend, turns + bend
                if child in best and best[child] <= score:
                    continue
                parent[child] = state
                best[child] = score
                h = (_distance(q, goal) if seen else
                     _distance(q, through) + _distance(through, goal))
                heappush(queue, (score[0]+h, score[1], h, next(serial), child))

    search((frozenset(), frozenset()))
    while candidates:
        _, _, _, route, bans = heappop(candidates)
        # The least-cost walk via an anchor may use one cell on both legs.
        # Every simple alternative must avoid that cell on at least one leg.
        # Search both possibilities instead of committing to the first leg.
        occupied = set()
        for p in route:
            if p in occupied:
                search((bans[0] | {p}, bans[1]))
                search((bans[0], bans[1] | {p}))
                break
            occupied.add(p)
        else:
            bends = [b for a, b, c in zip(route, route[1:], route[2:])
                     if a[0] != c[0] and a[1] != c[1]]
            return [start, *bends, goal]
    raise ValueError("局部引线无可用的正交路径")
