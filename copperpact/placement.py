"""Pack functional circuits by their measured pin geometry, in 10 mil units."""

from collections import Counter
from itertools import combinations
from math import ceil, isfinite

from .contract import string
from .layout import require

DIRECTIONS = ("right", "top", "left", "bottom")


def snap(distance):
    return 5 * round(distance / 5)


def up(distance):
    return 5 * ceil(distance / 5)


def rotate(x, y, angle):
    for _ in range(angle // 90):
        x, y = -y, x
    return x, y


def orient(part, x, y):
    """Native transform order is rotation, reflection in the Y axis, translation."""
    a, b = rotate(x, y, part["rotation"])
    return (-a if part.get("mirror") else a), b


def pins_at(part, shape):
    angle = part["rotation"]
    x, y = part["at"]
    for dx, dy, side in shape["pins"]:
        a, b = orient(part, dx, dy)
        side = DIRECTIONS[(DIRECTIONS.index(side)+angle//90) % 4]
        if part.get("mirror"):
            side = {"left": "right", "right": "left"}.get(side, side)
        yield [x+a, y+b, side]


def bounds(part, shape):
    x, y = part["at"]
    l, b, r, t = shape["body"]
    u, v = orient(part, l, b)
    a, c = orient(part, r, t)
    return x+min(u,a), y+min(v,c), x+max(u,a), y+max(v,c)


def text_width(value):
    """Conservative width in sheet units at the native attribute size."""
    return up(sum(9 if ord(ch) > 127 else 5 for ch in value))


def attributes(part, shape):
    """Use the same baseline coordinates when reserving ink and placing attributes."""
    l, b, r, t = bounds(part, shape)
    x, y = part["at"]
    sides = {pin[2] for pin in pins_at(part, shape)}
    if sides & {"top", "bottom"} and "right" not in sides:
        if part.get("label_side") == "left":
            return ([-up(-l)-5-text_width(part["ref"]), y+2],
                    [-up(-l)-5-text_width(part["binding"]["name"]), y-11])
        return [up(r)+5, y+2], [up(r)+5, y-11]
    if part.get("label_side") == "above":
        return [-up(-l), up(t)+15], [-up(-l), up(t)+2]
    # Some single-bank parts have a bounding box ending at the pin root.
    # Anchor their designator on the inner edge, clear of printed pin numbers.
    if sides == {"left"} and all(p[0] == l for p in pins_at(part, shape)):
        return [up(r), up(t)+2], [-up(-l), -up(-b)-12]
    if sides == {"right"} and all(p[0] == r for p in pins_at(part, shape)):
        return [-up(-l)-text_width(part["ref"]), up(t)+2], [-up(-l)-10, -up(-b)-12]
    return [-up(-l), up(t)+2], [-up(-l), -up(-b)-12]


def inversions(pairs):
    """Count strict inversions only. Shared destinations do not demand a flip."""
    return sum((a[1]-c[1])*(b[1]-d[1]) < 0
               for (a, b), (c, d) in combinations(pairs, 2))


def validate(shape, count):
    require(isinstance(shape, dict) and set(shape) == {"pins","body"}, "缺少符号几何")
    box, points = shape["body"], shape["pins"]
    require(type(box) is list and len(box) == 4 and
            all(type(n) in (float, int) and isfinite(n) and abs(n) <= 500 for n in box) and
            box[0] <= box[2] and box[1] <= box[3], "符号边界无效")
    require(type(points) is list and len(points) == count and
            all(type(p) is list and len(p)==3 and p[2] in DIRECTIONS and
                all(type(n) is int and n%5==0 and abs(n)<=500 for n in p[:2]) for p in points)
            and len({tuple(p[:2]) for p in points}) == count, "符号引脚缺失、重合或偏离网格")


def circuit(parts, rows, shapes, rails, angles):
    """Treat row order as a reading hint. Attach returns and branches to their nodes."""
    keys = [k for row in rows for k in row]
    def part(k):
        return parts[k]
    def pins(k):
        return list(pins_at(part(k), shapes[part(k)["code"]]))
    def abox(k):
        return bounds(part(k),shapes[part(k)["code"]])
    def nets(k):
        return set(part(k)["pins"]) - {None} - rails.keys()
    def connected(k, other):
        return [(a,b) for n,a in zip(part(k)["pins"],pins(k)) if n in nets(other)
                for m,b in zip(part(other)["pins"],pins(other)) if m==n]
    def aim(k, index, direction):
        if k not in angles:
            delta = DIRECTIONS.index(direction) - DIRECTIONS.index(pins(k)[index][2])
            part(k)["rotation"] = (part(k)["rotation"] + 90*delta) % 360
    def match(k, common):
        return next(i for i,n in enumerate(part(k)["pins"]) if n in common)
    def extents(k):
        l,b,r,t = abox(k)
        pts = pins(k)
        return (min(l,*[x for x,y,d in pts]),min(b,*[y for x,y,d in pts]),
                max(r,*[x for x,y,d in pts]),max(t,*[y for x,y,d in pts]))
    def move(k,x,y):
        part(k)["at"] = [snap(x),snap(y)]
    def shift(k,dx,dy):
        x,y = part(k)["at"]
        move(k,x+snap(dx),y+snap(dy))

    for k in keys:
        part(k).pop("label_side", None)
        part(k).update(at=[0,0],rotation=angles.get(k,0),mirror=False)
    # Choose a facing side from local connectivity, never a device identifier.
    for row in rows:
        for i,k in enumerate(row):
            sides = {p[2] for p in pins(k)}
            if len(sides)==1:
                if len(row) > 1:
                    aim(k,0,"right" if not i else "left")
                elif any(nets(k) & nets(o) for o in keys if o!=k):
                    aim(k,0,"left")
            elif len(pins(k))==2 and i:
                prev = row[i-1]
                common = nets(prev)&nets(k)
                if common:
                    j = match(k,common)
                    aim(k,j,"left")

    # A single-bank port can face its neighbour in either pin order. Mirror
    # only if fewer pairs are reversed and orientation was left to the solver.
    for row in rows:
        for i, k in enumerate(row):
            if k in angles or len(row) < 2 or len(pins(k)) < 2:
                continue
            if len({p[2] for p in pins(k)}) != 1:
                continue
            other = row[i-1] if i else row[i+1]
            direction = "left" if i else "right"
            def score():
                return inversions([(a,b) for a,b in connected(k, other)
                                   if a[2] == direction and b[2] == ("right" if i else "left")])
            before = score()
            if before:
                original = part(k)["rotation"]
                part(k).update(rotation=(original+180) % 360, mirror=True)
                if score() >= before:
                    part(k).update(rotation=original, mirror=False)

    # Reserve the entire name on outgoing ports. Direct segments need room
    # for exactly one readable name and turns around the symbol attributes.
    def gap(a,k):
        common = nets(a)&nets(k)
        longest = max((len(n) for n in common),default=0)
        right = max((len(n) for n,p in zip(part(a)["pins"],pins(a))
                     if n and n not in common and n not in rails and p[2]=="right"),default=0)
        left = max((len(n) for n,p in zip(part(k)["pins"],pins(k))
                    if n and n not in common and n not in rails and p[2]=="left"),default=0)
        power = max((len(n) for n,p in zip(part(a)["pins"],pins(a))
                     if n in rails and p[2]=="right"),default=0)
        bridge=0
        # Leave room for a vertical shunt on the incoming net. Its branch
        # must clear both the upstream annotation and the receiving pin.
        for child in keys:
            if (child not in (a, k) and len(pins(child)) == 2
                    and nets(child) & common and len(nets(child) & nets(k)) == 2
                    and {p[2] for p in pins(child)} == {"top", "bottom"}):
                bridge = max(bridge, 85)
        if len({p[2] for p in pins(a)})>1:
            for other in keys:
                if other != k and len(pins(other))==2 and len(nets(other)&nets(a))==2:
                    pairs = connected(other,a)
                    if len(pairs)==2 and all(pin[2]=="right" for _,pin in pairs):
                        bridge = max(bridge,5*max(map(len,nets(other)))+90)
        parallel = len(common) > 1
        # Budget the full attribute and an incoming stub on the next part.
        name_at = attributes(part(a), shapes[part(a)["code"]])[1][0]
        overhang = name_at + text_width(part(a)["binding"]["name"])-extents(a)[2]
        incoming = max((text_width(n) for n,p in zip(part(k)["pins"],pins(k))
                        if n and n not in common and p[2]=="left"), default=0)
        needed = overhang + incoming + 20 if incoming else 0
        return max(55, up(longest*5+20), up((right+left)*5+30), up(needed),
                   5*power+40 if power else 0, 80 if parallel else 0, bridge)

    previous = []
    for row in rows:
        placed = []
        for k in row:
            if placed:
                prev = placed[-1]
                pairs = connected(prev,k)
                facing = [a[1]-b[1] for a,b in pairs if a[2]=="right" and b[2]=="left"]
                vertical = [(a,b) for a,b in pairs if a[2]=="bottom" and b[2]=="top"]
                drop = [(a,b) for a,b in pairs if a[2]=="right" and b[2]=="top"]
                dx = extents(prev)[2]-extents(k)[0]+gap(prev,k)
                dy = part(prev)["at"][1]
                if facing:
                    dy = Counter(facing).most_common(1)[0][0]
                    if len(facing)>1 and len(set(facing))==len(facing):
                        dy = max(facing)+25
                        dx += 40
                if vertical:
                    a,b = vertical[0]
                    dx,dy = a[0]-b[0],a[1]-b[1]-60
                elif drop:
                    a,b = drop[0]
                    dy = a[1]-b[1]-20
                move(k,dx,dy)
            placed.append(k)

        if previous:
            # Align the second row under the devices it serves. A row of
            # parallel chains fans out from the same group of input terminals.
            floor = min(extents(i)[1] for i in previous)
            # An upward rail needs a lead, flag and lettering below the
            # previous row's model name. Keep a gap even at full text width.
            supply = any(rails.get(net) == "Power" and pin[2] == "top"
                         for k in row for net,pin in zip(part(k)["pins"],pins(k)))
            gap_below = 60 if supply else 45
            # A high feedback branch contributes to the upper margin. Use
            # the horizontal host's actual lower edge for the lower row.
            if supply and any(len(nets(k) & nets(o)) == 2 and len(pins(k)) == 2
                              for k in row for o in previous):
                gap_below = 50
            dy = floor-max(extents(i)[3] for i in row)-gap_below
            links = [(k,o) for k in row for o in previous if nets(k)&nets(o)]
            if links:
                deltas = [part(o)["at"][0]-part(k)["at"][0] for k,o in links]
                dx = snap(sum(deltas)/len(deltas))
                a,b = links[0]
                if len(row)>1 and len({o for k,o in links})==1 and len(pins(b))>2 and len(nets(a)&nets(b))>1:
                    side = {v[2] for u,v in connected(a,b)}
                    if side=={"right"}:
                        # Align the leading symbols of parallel chains.
                        neighbours = [k for k in previous if k != b and
                                      extents(k)[0] > extents(b)[2] and nets(k) & nets(b)]
                        column = min((extents(k)[0] for k in neighbours),
                                     default=extents(b)[2]+65)
                        dx = column-extents(row[0])[0]
                        if len(row)<len(previous) and min(v[1] for u,v in connected(a,b))>part(b)["at"][1]:
                            dy = max(extents(i)[3] for i in previous)-min(extents(i)[1] for i in row)+30
                # Align a local single-ended shunt with the free side of
                # its service pin, beyond all adjacent terminal labels.
                partners = connected(a,b)
                # A secondary chain tied to one side pin should straddle
                # that pin, so its branch can drop directly onto the chain.
                if len(links) >= 2 and len({o for _,o in links}) == 1:
                    ports = {tuple(pin) for child,_ in links for _,pin in connected(child,b)}
                    if len(ports) == 1:
                        px, _, side = next(iter(ports))
                        if side == "right":
                            ends = [pin[0] for child,_ in links for pin,_ in connected(child,b)]
                            dx = px+10-(min(ends)+max(ends))/2
                            # Allow a horizontal label on the approach to the
                            # tap, with the feeding bank under the main body.
                            lead = row[0]
                            if len({pin[2] for pin in pins(lead)}) == 1:
                                run = max((text_width(n) for n in nets(lead)), default=0)+35
                                limit = min(part(b)["at"][0], px-run)
                                shift(lead, min(0, limit-extents(lead)[2]-dx), 0)
                if len(links)==1 and len(partners)==1 and len(pins(a))==2:
                    terminal,port = partners[0]
                    if terminal[2]=="top" and port[2] in ("left","right"):
                        sign = 1 if port[2]=="right" else -1
                        span = max(50,max((5*len(n)+25 for n in nets(b)),default=0))
                        dx = port[0]+sign*span-terminal[0]
                        # Keep a bank of bypass elements clear of the signal
                        # branch. Centre the nearest one below its host.
                        if len(row) > 1 and a == row[-1] and not nets(row[-2]):
                            free = row[-2]
                            desired = min(part(b)["at"][0],
                                          terminal[0]+dx-text_width(part(free)["binding"]["name"])-35)
                            shift(free, desired-part(free)["at"][0]-dx, 0)
                # A two-terminal bridge across a device's parallel side
                # pins can sit above the row, outside the feedback path.
                for child,parent in links:
                    ends = connected(child,parent)
                    if (len(pins(child))==2 and len(ends)==2
                            and len(nets(child)&nets(parent))==2
                            and len({p[2] for p in pins(parent)})>1
                            and all(pin[2]=="right" for _,pin in ends)
                            and {p[2] for p in pins(child)}=={"left","right"}
                            and len(previous)+len(row)==len(keys)):
                        upper=max(ends,key=lambda pair:pair[1][1])
                        aim(child,pins(child).index(upper[0]),"left")
                        part(child)["label_side"] = "above"
                        self_left=min(p[0] for p in pins(child))
                        reach=up(max(len(n) for n in nets(child))*5+25)
                        shift(child,upper[1][0]+reach-self_left-dx,
                              max(extents(i)[3] for i in previous)+30-dy)
                        bypass = [k for k in row if not nets(k)]
                        if len(bypass) == 1:
                            free = bypass[0]
                            shift(free, part(parent)["at"][0]-part(free)["at"][0]-dx, 0)
                if len(row)==1 and len(pins(a))==2 and not (len(partners)==2 and all(v[2]=="right" for u,v in partners)):
                    # Bridge across two different nodes of a larger device.
                    partner = max(previous,key=lambda k:(len(nets(a)&nets(k)),len(pins(k))))
                    shared = nets(a)&nets(partner)
                    if len(shared)==2:
                        pairs = connected(a,partner)
                        if {s[2] for s in pins(a)} == {"top", "bottom"}:
                            part(a)["label_side"] = "left"
                        xs = [v[0] for u,v in pairs]
                        # Include both the incoming pins and the shunt width.
                        if any(v[2]=="bottom" for u,v in pairs):
                            dx = min(min(xs), extents(partner)[0])-25-extents(a)[2]
                        else:
                            dx = sum(xs)/len(xs)
                        dy = min(v[1] for u,v in pairs)-25
            else:
                anchors = [o for o in previous if len(pins(o))>2]
                mid = part(max(anchors,key=lambda o:len(pins(o))))["at"][0] if anchors else 0
                dx = mid-(extents(row[0])[0]+extents(row[-1])[2])/2
            for k in row:
                shift(k,dx,dy)
        previous.extend(row)

    left, bottom, right, top = [],[],[],[]
    for k in keys:
        l,b,r,t = extents(k)
        left.append(l-35)
        bottom.append(b-40)
        right.append(r+45)
        top.append(t+35)
        designator, model = attributes(part(k), shapes[part(k)["code"]])
        for anchor, text in ((designator,part(k)["ref"]), (model,part(k)["binding"]["name"])):
            left.append(anchor[0]-12)
            top.append(anchor[1]+15)
            right.append(anchor[0] + text_width(text) + 12)
        for net,(x,y,side) in zip(part(k)["pins"],pins(k)):
            if not net or net in rails:
                continue
            if any(net in nets(other) for other in keys if k!=other):
                continue
            room = up(len(net)*5+25)
            if side=="left":
                left.append(x-room)
            if side=="right":
                right.append(x+room)
            if side in ("bottom","top"):
                right.append(x+room)
    l,b,r,t = -up(-min(left)), -up(-min(bottom)), up(max(right)), up(max(top))+30
    for k in keys:
        shift(k,-l,-t)
    return r-l,t-b


def arrange(parts, groups, rails, angles, shapes):
    blocks, seen, used = [],set(),{}
    for index,group in enumerate(groups):
        require(type(group) is list and len(group)==2,"功能区需要标题与成员")
        title,rows=group
        string(title,25)
        require(type(rows) is list and rows and all(type(row) is list and row for row in rows),
                "功能区及器件行不能为空")
        keys = [k for row in rows for k in row]
        for k in keys:
            require(type(k) is str and k in parts and k not in seen,"重复或未知的功能区成员")
            seen.add(k)
            p=parts[k]
            require(len(p["pins"])<=12,"超过自动布局支持的引脚密度，请拆分功能页")
            code=p["code"]
            validate(shapes.get(code), len(p["pins"]))
            used[code]=shapes[code]
            p["group"]=index
        width,height=circuit(parts,rows,used,rails,angles)
        blocks.append((title,keys,max(width,up(40+len(title)*14)),height))
    require(seen == parts.keys(),"存在未分组器件")

    # Ordered shelf partition, minimizing height; allocate spare room to
    # align frame edges, without pulling connected devices apart.
    best={0:(0,[])}
    for end in range(1,len(blocks)+1):
        width=height=0
        for start in reversed(range(end)):
            width+=blocks[start][2]+10
            height=max(height,blocks[start][3])
            if width>1120:
                break
            if start in best:
                h,rows=best[start]
                if end not in best or h+height+10<best[end][0]:
                    best[end]=(h+height+10,rows+[(start,end,width-10,height)])
    # Keep at least 15 units above the top of the A4 title block (y=190).
    # The cost includes one trailing frame gutter.
    require(len(blocks) in best and best[len(blocks)][0]<=560,"功能区超出单页可用空间，请拆页")
    _,rows=best[len(blocks)]
    target=max(row[2] for row in rows)
    free = 560-best[len(blocks)][0]
    sparse = free >= 185 and len(rows) == 1 and len(blocks) > 1
    if sparse:
        target = max(target, 930)
    top=755-(15 if sparse else snap(free/2))
    frames=[]
    for start,end,width,height in rows:
        spare=min(1110-target, 0 if sparse else 50*(end-start))+target-width
        if sparse:
            height += 25
        x=35+snap((1110-width-spare)/2)
        for i in range(start,end):
            title,keys,w,h=blocks[i]
            pad=5*(spare//(5*(end-i)))
            spare-=pad
            frames.append(dict(title=f"{i+1:02d}   {title}",box=[x,top,w+pad,height]))
            for k in keys:
                a,b=parts[k]["at"]
                parts[k]["at"]=[x+a+snap(pad/2),top+b-snap((height-h)/2)]
            x+=w+pad+10
        top-=height+10
    index = signal_index(parts, rails)
    panels = reference_panels(parts, used, frames, index) if sparse else []
    if sparse:
        # Align the return row of separate banks when the slack permits it.
        returns = [p for p in parts.values() if len(p["pins"]) == 2 and any(rails.get(n) == "AnalogGround"
                   and pin[2] == "bottom" for n,pin in zip(p["pins"], pins_at(p,used[p["code"]])))]
        if returns:
            low = min(p["at"][1] for p in returns)
            for p in returns:
                if p["at"][1]-low <= 10:
                    p["at"][1] = low
        # Centre the entire composition, including any reference tables.
        bottom = min(f["box"][1]-f["box"][3] for f in frames+panels)
        shift_y = max(205-bottom, snap((755-frames[0]["box"][1]-(bottom-185))/2))
        for f in frames+panels:
            f["box"][1] += shift_y
            for text in f.get("texts", []):
                text[1] += shift_y
        for p in parts.values():
            p["at"][1] += shift_y
    require(all(f["box"][1] <= 755 and f["box"][1]-f["box"][3] >= 205
                for f in frames+panels), "功能区与图签或页边过近")
    return dict(style="functional.v3", frames=frames, rails=rails, shapes=used,
                index=[] if panels else index, panels=panels)


def reference_panels(parts, shapes, frames, index):
    """Spend spare space on verified pin numbers. Never infer port semantics."""
    x, y, _, height = frames[0]["box"]
    top = y-height-15
    right = frames[-1]["box"][0]+frames[-1]["box"][2]
    groups = []
    if index:
        groups.append(("跨区信号", index))
    for p in sorted(parts.values(), key=lambda p: (p["group"], *p["at"])):
        shape = shapes[p["code"]]
        if len(p["pins"]) >= 2 and len({pin[2] for pin in shape["pins"]}) == 1:
            title = f'{p["group"]+1:02d}    {p["ref"]}  引脚对照'
            groups.append((title, [(str(i), net or "NC") for i,net in enumerate(p["pins"],1)]))
    if len(groups) < 2:
        return []
    h = 55+25*max(len(rows) for _,rows in groups)
    if top-h < 205:
        return []
    widths = []
    for title, rows in groups:
        label = max(text_width(a) for a,_ in rows) + 35
        width = max(text_width(title)*2, label+max(text_width(b) for _,b in rows)*1.4)
        widths.append((up(width+50), label))
    spare = right-x-15*(len(groups)-1)-sum(w for w,_ in widths)
    if spare < 0:
        return []
    panels = []
    for i, ((title, rows), (w, label)) in enumerate(zip(groups, widths)):
        extra = 5*(spare//(5*(len(groups)-i)))
        spare -= extra
        w += extra
        texts = [[x+18, top-24, title, True]]
        for n, (a,b) in enumerate(rows):
            baseline = top-50-25*n
            texts.extend([[x+18, baseline, a, False], [x+18+label, baseline, b, False]])
        panels.append(dict(box=[x,top,w,h], texts=texts))
        x += w+15
    return panels

def signal_index(parts,rails):
    """Cross-reference grouped endpoints, never infer signal directions."""
    endpoints={}
    for p in sorted(parts.values(),key=lambda p:(p["group"],*p["at"])):
        for n,net in enumerate(p["pins"],1):
            if net and net not in rails:
                group=endpoints.setdefault(net,{}).setdefault(p["group"],[])
                group.append(f'{p["ref"]}.{n}')
    lines=[]
    for net,groups in endpoints.items():
        if len(groups)>1:
            value="     /     ".join(f'{g+1:02d}   '+", ".join(refs) for g,refs in groups.items())
            lines.append([net,value])
    # This optional native index fits in the free space left of the A4 stamp.
    if len(lines)>7 or any(len(a)>20 or len(b)>47 for a,b in lines):
        return []
    return lines
