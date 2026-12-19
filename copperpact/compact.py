"""Refine initial placement using routed alternatives inside one functional frame."""

from itertools import combinations
from math import hypot

from .placement import attributes, bounds, pins_at, snap, text_width, up
from .routing import preview_routes
from .tracks import STEP, distance, flag_box, label_box
from .wire_quality import quality


def _envelope(p, shape):
    l,b,r,t = bounds(p,shape)
    pins = list(pins_at(p,shape))
    return (min(l,*(x for x,y,d in pins)), min(b,*(y for x,y,d in pins)),
            max(r,*(x for x,y,d in pins)), max(t,*(y for x,y,d in pins)))


def _gap(a,b):
    return hypot(max(0, a[0]-b[2], b[0]-a[2]), max(0, a[1]-b[3], b[1]-a[3]))


def _measure(parts,shapes,rails,width,height):
    frame = dict(box=[0,height,width,height])
    page = dict(style="functional.v3",frames=[frame],shapes=shapes,rails=rails)
    routes = preview_routes(dict(parts=parts,page=page))
    points, wires = [],[]
    owners = {tuple(pin[:2]):(key,n) for key,p in parts.items()
              for n,pin in enumerate(pins_at(p,shapes[p["code"]]))}
    flags = {}
    short = vertical = crowd = 0
    for p in parts.values():
        shape = shapes[p["code"]]
        l,b,r,t = _envelope(p,shape)
        points.extend(((l,b),(r,t)))
        for (x,y),s in zip(attributes(p,shape),(p["ref"],p["binding"]["name"])):
            points.extend(((x,y),(x+text_width(s),y+9)))
    for i,wire in enumerate(routes):
        line = []
        for path in [wire["line"],*wire.get("branches",())]:
            nodes = list(zip(path[::2],path[1::2]))
            points.extend(nodes)
            for a,b in zip(nodes,nodes[1:]):
                line.extend((*a,*b))
                short += distance(a,b)==STEP
        wires.append(dict(id=str(i),line=line))
        size = text_width(wire["net"])
        if wire["flag"]:
            flags[owners[tuple(line[:2])]] = wire["flag"]
            points.extend(flag_box(*wire["line"][-2:],size,wire["flag"]))
        elif wire["label"]:
            x,y,angle = wire["label"]
            vertical += bool(angle%180)
            points.extend(label_box(x,y,size,angle))
            # A name on a direct span should have room on both sides.
            if len(line)==4 and tuple(line[-2:]) in owners:
                crowd += max(0,size+20-distance(line[:2],line[2:]))
    q = quality(dict(wires=wires))
    xs,ys = zip(*points)
    box = min(xs),min(ys),max(xs),max(ys)
    span = box[2]-box[0]+box[3]-box[1]
    score = (q["crossings"],vertical,short,q["bends"],crowd,q["length"],span)
    return score,flags,box


def _cuts(parts, shapes, axis):
    """Move a whole bank together. Do not break an aligned column or pin row."""
    envelopes = {k:_envelope(p,shapes[p["code"]]) for k,p in parts.items()}
    positions = sorted({p["at"][axis] for p in parts.values()})
    for lo,hi in zip(positions,positions[1:]):
        if hi-lo<35:
            continue
        keys = {k for k,p in parts.items() if p["at"][axis]>=hi}
        pairs = [(envelopes[a],envelopes[b]) for a in keys for b in parts if b not in keys]
        # Where rows overlap in projection, preserve the gutter on the other axis.
        other = 1-axis
        space = min((a[axis]-b[axis+2] for a,b in pairs
                     if max(a[other],b[other])-min(a[other+2],b[other+2])<20),
                    default=hi-lo)
        limit = min(hi-lo-25,space-(45 if axis==0 else 35),35)
        if limit>=STEP:
            yield keys,STEP*int(limit//STEP)


def _spread(parts, rows, shapes, gutter):
    """Open a row only where a label projects onto the next part or field."""
    trial, extra = dict(parts), 0
    for row in rows:
        reserved = []
        shift = 0
        for key in sorted(row, key=lambda k:parts[k]["at"][0]):
            part = parts[key]
            shape = shapes[part["code"]]
            boxes = [_envelope(part, shape)]
            for (x,y), value in zip(attributes(part,shape), (part["ref"],part["binding"]["name"])):
                boxes.append((x-1, y, x+text_width(value)+1, y+9))
            # Carry the offset down the row so fixing one overlap cannot
            # shrink the original symbol spacing in the next pair.
            for i,(l,b,r,t) in enumerate(boxes):
                for j,low,right,high in reserved:
                    if (i or j) and max(b,low) <= min(t,high) and l+shift <= right:
                        shift = up(right + gutter - l)
            reserved.extend((i,b,r+shift,t) for i,(_,b,r,t) in enumerate(boxes))
            if shift:
                x,y = part["at"]
                trial[key] = dict(part, at=[x+shift,y])
        extra = max(extra, shift)
    return trial, extra


def refine(parts,rows,shapes,rails,width,height):
    """Bounded local search for new drawings only. Never reposition a saved sheet."""
    keys = [k for row in rows for k in row]
    if len(keys)<2 or width>1150 or height>560:
        return width,height
    # Reserve side room during trials for a flag next to stacked attributes.
    # Only the measured footprint contributes to the final shelf width.
    room = width+4*STEP
    def local(k):
        x,y = parts[k]["at"]
        return dict(parts[k],group=0,at=[x,y+height])
    active = {k:local(k) for k in keys}
    try:
        best,flags,box = _measure(active,shapes,rails,room,height)
    except ValueError:
        # A compact seed can be unroutable when the actual attribute width
        # exceeds the symbol gutter. Recheck each alternative with full routing.
        for gutter in (2*STEP, 4*STEP):
            trial, extra = _spread(active, rows, shapes, gutter)
            if not extra or width+extra > 1150:
                return width,height
            try:
                best,flags,box = _measure(trial,shapes,rails,room+extra,height)
            except ValueError:
                continue
            active, room = trial, room+extra
            break
        else:
            # Keep the original placement and final diagnostic on failure.
            return width,height

    def improve(trial):
        nonlocal best,box,active
        try:
            score,marks,extent = _measure(trial,shapes,rails,room,height)
        except ValueError:
            return False
        if (flags!=marks or score>=best or any(a>b for a,b in zip(score[:-1],best[:-1]))
                or score[-1]>best[-1]+15):
            return False
        active,best,box = trial,score,extent
        return True

    # Where another branch runs immediately above a bank of horizontal parts,
    # try keeping both fields together below it instead of doglegging the wire.
    for row in rows:
        bank = [k for k in row if len(active[k]["pins"])==2 and not active[k].get("label_side")
                and {d for x,y,d in pins_at(active[k],shapes[active[k]["code"]])}=={"left","right"}]
        if bank and best[3]:
            trial = dict(active)
            for k in bank:
                trial[k] = dict(active[k],label_side="below")
            improve(trial)

    for axis in (0,1):
        for keys_to_shift,limit in _cuts(active,shapes,axis):
            for step in sorted({limit, max(STEP,snap(limit/2)),STEP},reverse=True):
                trial = dict(active)
                for k in keys_to_shift:
                    x,y = active[k]["at"]
                    trial[k] = dict(active[k],at=[x-step,y] if axis==0 else [x,y-step])
                shapes_at = {k:_envelope(p,shapes[p["code"]]) for k,p in trial.items()}
                if any(_gap(shapes_at[a],shapes_at[b])<25 for a,b in combinations(trial,2)):
                    continue
                if improve(trial):
                    break

    # Centre actual content (including rail glyphs), not just symbol origins.
    l,b,r,t = box
    w,h = up(r-l+50),up(t-b+65)
    dx,dy = snap((w-l-r)/2),snap((h-30-t-b)/2)
    for k,p in active.items():
        x,y = p["at"]
        parts[k]["at"] = [x+dx,y+dy-h]
        if p.get("label_side"):
            parts[k]["label_side"] = p["label_side"]
    return w,h
