"""Improve only the arms of approved WIREs reached from moving pins."""
from .detour import path
from .placement import text_width
from .preservation import topology
from .reroute import move_terminals
from .sheet import ensure, leads
from .terminals import (check_anchors, check_tracks, crossings, edges, ends,
                        flag_cells, mark_cells, occupied, side_entries)
from .tracks import STEP, VECTORS, Board, distance, label_box, plus, segment


def direction(a,b):
    length = distance(a,b)
    return tuple((v-u)//length for u,v in zip(a,b))


def _length(points):
    return sum(distance(a,b) for a,b in zip(points,points[1:]))


def _within_limits(points,start,goal):
    # A long existing run may be straightened, never extended via a shortcut.
    if distance(start,goal)>_length(points):
        return False
    for old,bend,new in ((points[0],points[1],start),(points[-1],points[-2],goal)):
        if (new[0]==bend[0] or new[1]==bend[1]) and distance(new,bend)>max(75,distance(old,bend)):
            return False
    return True


def _arm(terms, pins, ident, start):
    """Stop at the first real terminal, including splits between native groups."""
    points, offsets = [start], set()
    while True:
        here = points[-1]
        choices = [(i,tuple(q)) for key,i,q in terms[here]
                   if key == ident and i//4 not in offsets]
        if len(choices) != 1:
            break
        i,point = choices[0]
        offsets.add(i//4)
        points.append(point)
        if point in pins or len(terms[point]) != 2:
            break
    return points, offsets


def _direct(before, wires, targets, labels, follow):
    """Try a straight connection even if an obsolete elbow would block a pin."""
    pins = {tuple(p) for part in before["parts"] for p in part["points"]}
    terms = ends(before)
    direct, shifted = set(), {}
    for ident,tips in targets.items():
        wire = wires[ident]
        line = wire["line"]
        i = min(tips)
        points, offsets = _arm(terms,pins,ident,tuple(line[i:i+2]))
        if len(offsets)*4 != len(line) or points[-1] not in pins or len(terms[points[-1]]) != 1:
            continue
        start = tips[i][1]
        _,j,_ = terms[points[-1]][0]
        goal = tips[j][1] if j in tips else points[-1]
        if (start[0]==goal[0]) == (start[1]==goal[1]):
            continue
        if not (direction(points[0],points[1]) == direction(start,goal)
                == direction(points[-2],points[-1])):
            continue
        if len(points)>2 and not _within_limits(points,start,goal):
            continue
        tag = labels.get(ident)
        if tag and tuple(tag["at"]) not in segment(start,goal):
            # Only a rigid translation of an entire two-component straight wire.
            if not (follow and len(line)==4 and j in tips and tips[i][0]!=tips[j][0]):
                continue
            dx,dy = start[0]-points[0][0],start[1]-points[0][1]
            across = dy if start[1]==goal[1] else dx
            if not across or (points[-1][0]+dx,points[-1][1]+dy)!=goal:
                continue
            x,y = tag["at"]
            shifted[ident] = dict(id=tag["id"],old=tag["at"],at=[x+dx,y+dy])
        elif len(line)==4:
            continue  # Preserve the existing limits for an ordinary axial slide.
        wire["line"] = [*start,*goal]
        direct.add(ident)
    return direct, shifted


def moved_guard(guard, shifts):
    if not shifts:
        return guard
    labels = dict(guard["labels"])
    for key,shift in shifts.items():
        labels[key] = dict(labels[key],at=shift["at"])
    return dict(guard,labels=labels)


def _check_labels(guard, shifts, frames, targets, before, rails):
    labels = guard["labels"]
    flags = flag_cells(before,labels,rails)
    for key in shifts:
        tag = labels[key]
        area = label_box(*tag["at"],text_width(tag["net"]),tag["rotation"])
        frame = frames[next(iter(targets[key].values()))[0]]
        ensure(all(map(frame.inside,area)), "随动网标越框")
        ensure(area.isdisjoint(flags), "随动网标遮挡电源标记")
        for other,peer in labels.items():
            if other != key:
                ensure(area.isdisjoint(label_box(*peer["at"],text_width(peer["net"]),peer["rotation"])),
                       "随动网标与其他网标重叠")


def _cells(line):
    return {p for a,b in edges(line) for p in segment(a,b)}


def _spacing(points, fixed):
    """Count one-cell runs and cells with no blank grid line to the next wire."""
    short = crowded = 0
    for a,b in zip(points,points[1:]):
        short += distance(a,b) == STEP
        crowded += sum(any(plus(p,d) in fixed for d in VECTORS.values())
                       for p in segment(a,b)[:-1])
    return short,crowded


def _lead_limits(old, new):
    return all(distance(new[i],new[j]) <= max(75,distance(old[i],old[j]))
               for i,j in ((0,1),(-1,-2)))


def _spread(points, fixed, blocked, box, anchor):
    """Slide the span between two opposite turns by one grid step, at most once."""
    score = _spacing(points,fixed)
    left,bottom,right,top = box
    expected = _length(points)//STEP + 1
    for i in range(1,len(points)-2):
        if score == (0,0):
            break
        a,b,c,d = points[i-1:i+3]
        along = direction(a,b)
        if along != direction(c,d) or along == direction(b,c):
            continue
        for delta in (-STEP,STEP):
            if distance(a,b)+delta < STEP or distance(c,d)-delta < STEP:
                continue
            u,v = plus(b,along,delta),plus(c,along,delta)
            candidate = [*points[:i],u,v,*points[i+2:]]
            if not _lead_limits(points,candidate) or not all(
                    left<=x<=right and bottom<=y<=top for x,y in candidate):
                continue
            cells = {p for x,y in zip(candidate,candidate[1:]) for p in segment(x,y)}
            if (len(cells) != expected or not cells.isdisjoint(blocked)
                    or (anchor is not None and anchor not in cells)):
                continue
            cost = _spacing(candidate,fixed)
            if cost != score and all(x<=y for x,y in zip(cost,score)):
                points,score = candidate,cost
    return points


def _shorten(after, wire, start, box, pins, labels, obstacles):
    terms = ends(after)
    ident, old = wire["id"],wire["line"]
    points, offsets = _arm(terms,pins,ident,start)
    if len(points)<3:
        return
    goal = points[-1]
    keep = [old[i:i+4] for i in range(0,len(old),4) if i//4 not in offsets]
    fixed = {p for w in after["wires"] if w["id"]!=ident for p in _cells(w["line"])}
    fixed.update(p for row in keep for p in segment(row[:2],row[2:]))
    first = direction(start,points[1])
    # validate() has verified each unnamed free end as a rail flag and reserved
    # its glyph. Keep the tip fixed, but allow a clear side entry there.
    degree = len(terms[goal])
    flag = goal not in pins and degree == 1 and not wire["net"] and ident not in labels
    joint = goal not in pins and degree >= 3
    last = None if joint else direction(points[-2],goal)
    tag = labels.get(ident)
    anchor = tuple(tag["at"]) if tag else None
    if anchor in fixed:
        anchor = None
    blocked = (obstacles | fixed) - {start,goal}
    previous = _length(points)
    bends = sum(a[0]!=c[0] and a[1]!=c[1] for a,c in zip(points,points[2:]))
    route = None
    for entry in (last,None) if flag else (last,):
        try:
            candidate = path(start,goal,first,entry,blocked,box,through=anchor)
        except ValueError:
            continue
        length = _length(candidate)
        if length>previous or len(candidate)-2>bends:
            continue
        if len(candidate)>6 or length>distance(start,goal)+40:
            continue
        # A new flag approach must also improve on the original-direction search.
        if flag and entry is None:
            if direction(goal,candidate[-2]) == last or not _lead_limits(points,candidate):
                continue
            if route and length==_length(route) and len(candidate)==len(route):
                continue
        if route is None or (length<=_length(route) and len(candidate)<=len(route)):
            route = candidate
    if route is None:
        return
    if _length(route)==previous and len(route)==len(points):
        route = points  # Equal cost: adjust the existing lane, never swap in a distant one.
    route = _spread(route,fixed,blocked,box,anchor)
    if route == points:
        return
    replacements = [[*a,*b] for a,b in zip(route,route[1:])]
    wire["line"] = [v for row in replacements+keep for v in row]


def route(job,before,after,guard,targets,owners,follow_labels):
    """Try aligned spans first. A blocked shortcut falls back to fixed anchors."""
    wires = {w["id"]:w for w in after["wires"]}
    original = {w["id"]:w["line"] for w in before["wires"]}
    page = job["page"]
    frames = {p["ref"]:Board(page["frames"][p["group"]]) for p in job["parts"].values()}
    reservations = occupied(job,after,guard)
    # Only unchanged native geometry can retain a side entry. A newly
    # proposed wire must clear the whole envelope, including the pin face.
    saved_sides = {edge:points for edge,points in side_entries(job,before).items()
                   if edge[0] not in targets}
    base_crossings = crossings(before)
    crossed = {key for a,b,_,_ in base_crossings for key in (a,b)}
    eligible = {key:tips for key,tips in targets.items() if key not in crossed}
    direct, shifts = _direct(before,wires,eligible,guard["labels"],follow_labels)

    def validate(active):
        ensure(leads(after)==owners and topology(after)==topology(before), "移动会改变端点或接点")
        ensure(crossings(after)==base_crossings, "移动会改变非连接交叉")
        check_anchors(after,active["labels"])
        check_tracks(after,active["labels"],page["rails"],*reservations,side=saved_sides)

    active = moved_guard(guard,shifts)
    try:
        _check_labels(active,shifts,frames,targets,before,page["rails"])
        pending = {key:tips for key,tips in targets.items() if key not in direct}
        move_terminals(job,before,after,active,pending,owners)
        validate(active)
    except ValueError:
        if not direct:
            raise
        for key in targets:
            wires[key]["line"] = original[key][:]
        active, shifts = guard, {}
        move_terminals(job,before,after,guard,targets,owners)
        validate(active)

    ink,symbols,_ = reservations
    blocked = ink | symbols | mark_cells(after,active["labels"],page["rails"])
    pins = {tuple(p) for part in after["parts"] for p in part["points"]}
    for start,ref,key in sorted((pt,ref,key) for key,tips in eligible.items() for ref,pt in tips.values()):
        wire = wires[key]
        old = wire["line"]
        _shorten(after,wire,start,frames[ref].box,pins,active["labels"],blocked)
        if wire["line"] is not old:
            try:
                validate(active)
            except ValueError:
                wire["line"] = old
    return shifts
