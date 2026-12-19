"""Plan all moving terminals together. Retain every untouched segment."""
from dataclasses import dataclass

from .detour import path
from .sheet import ensure
from .terminals import mark_cells, occupied, slide
from .tracks import Board, distance, plus, segment


@dataclass(frozen=True)
class Span:
    ref: str
    start: tuple
    goal: tuple
    direction: tuple
    anchor: tuple | None
    joint: bool


def move_terminals(job, before, after, guard, targets, owners):
    """Resolve each original segment once, before any segment can be split."""
    pending = {}
    for wire in after["wires"]:
        ident, line = wire["id"],wire["line"]
        tips = targets.get(ident,{})
        for index in sorted({offset//4*4 for offset in tips}):
            ends = [index,index+2]
            moving = [i for i in ends if i in tips]
            # Stable orientation even if the editor reverses a double-ended line.
            i = min(moving,key=lambda pos:line[pos:pos+2])
            j = ends[1] if i == index else index
            point,fixed = tuple(line[i:i+2]),tuple(line[j:j+2])
            ref,start = tips[i]
            both = j in tips
            goal = tips[j][1] if both else fixed
            dx,dy = start[0]-point[0],start[1]-point[1]
            across = ((point[0] == fixed[0] and (dx or goal[0]!=fixed[0])) or
                      (point[1] == fixed[1] and (dy or goal[1]!=fixed[1])))
            if both:
                ensure(sum((b-a)*(v-u) for a,b,u,v in zip(point,fixed,start,goal)) > 0,
                       "同段两端重合或次序反转")
            if not across or not (job and guard):
                if both:
                    ensure(5 <= distance(start,goal) <= max(75,distance(point,fixed)),
                           "引线长度越界")
                    line[i:i+2],line[j:j+2] = start,goal
                else:
                    slide(wire,i,point,fixed,(dx,dy),owners[ident]!=ref or len(line)>4)
                continue
            old = segment(point,fixed)
            d = tuple((b-a)//5 for a,b in zip(old[0],old[1]))
            label = guard["labels"].get(ident)
            through = tuple(label["at"]) if label else None
            pending[ident,index] = Span(ref,start,goal,d,through if through in old else None,not both)
    if pending:
        local_paths(job,before,after,guard,pending)


def _local(points):
    return (len(points) <= 6 and sum(distance(a,b) for a,b in zip(points,points[1:]))
            <= distance(points[0],points[-1])+40)


def _route(start, goal, d, through, box, blocked, recent):
    # Prefer two cells of straight lead at each end and keep a blank cell
    # between parallel detours. Relax only these preferences in tight spaces.
    gap = {(x+dx,y+dy) for x,y in recent for dx,dy in ((5,0),(-5,0),(0,5),(0,-5))}
    a,b = plus(start,d),plus(goal,d,-5)
    if distance(start,goal) >= 20:
        try:
            anchor = None if through in (start,goal) else through
            middle = path(a,b,d,d,blocked | gap | {start,goal},box,through=anchor)
            candidate = [start,*middle[1:-1],goal]
            if len(candidate) <= 4 and _local(candidate):
                return candidate
        except ValueError:
            pass
    return path(start,goal,d,d,blocked,box,through=through)


def local_paths(job, before, after, guard, pending):
    """Route coupled pins against their final footprints and one another's escape cells."""
    page = job["page"]
    ink, symbols, _ = occupied(job, after, guard)
    marks = mark_cells(before,guard["labels"],page["rails"])
    frames = {p["ref"]:Board(page["frames"][p["group"]]).box for p in job["parts"].values()}
    requests, fixed = [], set()
    for wire in after["wires"]:
        ident = wire["id"]
        line = wire["line"]
        for i in range(0,len(line),4):
            span = pending.get((ident,i))
            if span is None:
                fixed.update(segment(line[i:i+2],line[i+2:i+4]))
                continue
            start,goal,d = span.start,span.goal,span.direction
            ensure({start,goal}.isdisjoint(ink | marks), "末端被文字遮挡 " + span.ref)
            escape = {start,plus(start,d),goal,plus(goal,d,-5)}
            requests.append((line,i,span,escape))

    def solve(order):
        recent = set()
        results = []
        for request in order:
            line,index,span,_ = request
            start,goal,d = span.start,span.goal,span.direction
            ensure(start not in fixed and start not in recent, "移动后的引脚占用其他线路")
            avoid = set()
            for other in requests:
                if other is request:
                    continue
                shared = span.joint and other[2].joint and other[2].goal == goal
                avoid.update(other[-1] - {goal} if shared else other[-1])
            if not span.joint:
                ensure(goal not in fixed and goal not in recent, "移动后的对端占用其他线路")
            blocked = ((fixed | symbols | recent) - {start,goal}) | ink | marks | avoid
            points = _route(start,goal,d,span.anchor,frames[span.ref],blocked,recent)
            route = []
            for a,b in zip(points,points[1:]):
                route.extend((*a,*b))
                recent.update(segment(a,b))
            ensure(_local(points), "绕行超出局部重布范围")
            results.append((line,index,route))
        return results

    # Commit no tentative lines on a failed search. Parallel pins may
    # require opposite ordering depending on the direction of movement.
    requests.sort(key=lambda r:(r[2].start,r[2].goal))
    try:
        routed = solve(requests)
    except ValueError:
        if len(requests) < 2:
            raise
        routed = solve(reversed(requests))
    # Splice in descending order so one new elbow cannot shift the next index.
    for line,index,route in sorted(routed,key=lambda r:r[1],reverse=True):
        line[index:index+4] = route
