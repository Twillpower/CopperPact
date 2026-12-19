"""Orthogonal in-frame routing. Internal points use a 5-unit lattice."""
from collections import defaultdict
from heapq import heappush, heappop
from itertools import combinations, count

from .layout import require
from .placement import attributes, bounds, pins_at, text_width, up

STEP = 5
VECTORS = {"right":(1,0), "left":(-1,0), "top":(0,1), "bottom":(0,-1)}


def plus(p, d, n=STEP):
    return p[0]+n*d[0], p[1]+n*d[1]


def distance(a,b):
    return abs(a[0]-b[0])+abs(a[1]-b[1])


def segment(a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    require((dx==0)!=(dy==0) and dx%STEP==dy%STEP==0,"引线坐标无效")
    n=distance(a,b)//STEP
    return [(a[0]+i*(dx//n),a[1]+i*(dy//n)) for i in range(n+1)]


def rectangle(l,b,r,t):
    return {(x,y) for x in range(up(l),int(r)+1,STEP) for y in range(up(b),int(t)+1,STEP)}


def corners(track, taps=()):
    result = [track[0]]
    for a,b,c in zip(track,track[1:],track[2:]):
        if b in taps or (a[0]==b[0])!=(c[0]==b[0]):
            result.append(b)
    result.append(track[-1])
    return result


def label_box(x,y,width,angle):
    if angle%180:
        return rectangle(x-8,y,x-2,y+width)
    return rectangle(x,y+2,x+width,y+8)


def flag_box(x,y,width,flag):
    return (rectangle(x-width/2-3,y+2,x+width/2+3,y+19) if flag=="Power"
            else rectangle(x-9,y-11,x+9,y-1))


def wire(net,points,label=None,flag=None):
    result=dict(net=net,line=[value for p in points for value in p],label=label,flag=flag)
    return result


class Board:
    def __init__(self,frame):
        x,y,w,h=frame["box"]
        self.box=(x+5,y-h+5,x+w-5,y-30)
        self.envelopes = []
        self.obstacles=set()
        self.symbols=set()
        self.ink=set()
        self.lines=set()
        self.exits=set()
        self.ports=set()
        self.straight={}
        self.routes=[]

    def inside(self,p):
        x,y=p
        l,b,r,t=self.box
        return l<=x<=r and b<=y<=t

    def free(self,points):
        return all(self.inside(p) and p not in self.obstacles and p not in self.lines
                   and p not in self.ink and p not in self.exits for p in points)

    def reserve(self,part,shape,pins,*,anchors=None):
        l,b,r,t=bounds(part,shape)
        # Test continuous bounds before snapping obstacles. A small body
        # between grid points must not disappear, even with all pins NC.
        left = min([l] + [x for x, _, _ in pins])
        bottom = min([b] + [y for _, y, _ in pins])
        right = max([r] + [x for x, _, _ in pins])
        top = max([t] + [y for _, y, _ in pins])
        require(self.inside((left, bottom)) and self.inside((right, top)),
                "符号越出功能区 " + part["ref"])
        for x1, y1, x2, y2, ref in self.envelopes:
            require(right < x1 or x2 < left or top < y1 or y2 < bottom,
                    "符号或引脚范围重叠 " + ref + " / " + part["ref"])
        symbol = rectangle(left, bottom, right, top)
        require(not self.ink.intersection(symbol), "器件标注重叠 " + part["ref"])
        # Labels reserve the same baselines submitted to the editor. Actual
        # values can be abbreviated by a library so budget for the model name.
        if "binding" in part:
            if anchors is None:
                anchors = attributes(part, shape)
            for (x, y), value in zip(anchors, (part["ref"], part["binding"]["name"])):
                end = x + text_width(value)
                require(self.inside((x,y)) and self.inside((end,y+9)),
                        "器件标注越出功能区 " + part["ref"])
                ink = rectangle(x-1, y, end+1, y+9)
                require(not self.ink.intersection(ink) and not self.symbols.intersection(ink),
                        "器件标注重叠 " + part["ref"])
                self.ink.update(ink)
        self.envelopes.append((left, bottom, right, top, part["ref"]))
        self.symbols.update(symbol)
        self.obstacles.update(rectangle(l-3,b-3,r+3,t+3))
        for net,(a,c,d) in zip(part["pins"],pins):
            if net:
                self.ports.add((a,c))
            require(self.inside((a,c)), "引脚越出功能区")
            self.obstacles.add((a,c))
            self.obstacles.add(plus((a,c),VECTORS[d],-5))
            self.exits.add(plus((a,c),VECTORS[d]))

    def stub(self,net,terminal,flag):
        p,d=terminal
        width=text_width(net)
        dx,dy=d
        self.exits.discard(plus(p,d))
        candidates=[]
        if flag:
            sign=1 if flag=="Power" else -1
            if sign==dy:
                candidates.append(([p,plus(p,d,15)],None))
            if dx and all(plus(p,(0,sign),z) not in self.ports for z in range(5,30,5)):
                for length in (15,25,35,45,55):
                    corner=plus(p,d,length)
                    candidates.append(([p,corner,plus(corner,(0,sign),15)],None))
        for extra in (0,5,10):
            span=(width+10 if dx<0 else 15)+extra
            end=plus(p,d,span)
            if dx:
                candidates.append(([p,end],[*end,0 if dx>0 else 180]))
                if dx>0:
                    candidates.append(([p,plus(p,d,max(span,width+10))],[*plus(p,d),0]))
            else:
                for sign in (1,-1):
                    tip=plus(end,(sign,0),15 if sign>0 else width+10)
                    candidates.append(([p,end,tip],[*tip,0]))
        for pts,label in candidates:
            steps={v for a,b in zip(pts,pts[1:]) for v in segment(a,b)}-{p}
            if label:
                ink=label_box(label[0],label[1],width,label[2])
            else:
                ink=flag_box(*pts[-1],width,flag)
            if self.free(steps|ink):
                self.lines.update(steps|{p})
                self.ink.update(ink)
                self.routes.append(wire(net,pts,label,flag if not label else None))
                return
        raise ValueError("标签越出或遮挡 "+net+" "+str(p))

    def path(self,start,goals,blocked):
        # Prefer a clear route. A crossing may be used only if a full
        # no-crossing search failed and both segments continue straight.
        clear = self.search(start, goals, blocked, False)
        if clear or not self.straight:
            return clear
        return self.search(start, goals, blocked, True)

    def search(self, start, goals, blocked, allow_crossing):
        # State includes entering direction. A turn costs about four grid
        # steps. Cross only a straight interior, never a corner or junction.
        serial=count()
        todo=[]
        cost={}
        parent={}
        def push(p,d,score,prev):
            if score<cost.get((p,d),float("inf")):
                estimate=min(distance(p,q) for q in goals)
                cost[p,d]=score
                parent[p,d]=prev
                heappush(todo,(score+estimate,score,next(serial),p,d))
        if start[0] in blocked:
            return None
        push(start[0],start[1],0,None)
        while todo:
            _,score,_,p,d=heappop(todo)
            if score!=cost[p,d]:
                continue
            if p in goals and (goals[p] is None or goals[p]==d):
                track=[]
                state=(p,d)
                while state:
                    track.append(state[0])
                    state=parent[state]
                return track[::-1]
            for step in VECTORS.values():
                if step==(-d[0],-d[1]):
                    continue
                if p in self.lines and step!=d:
                    continue
                q=plus(p,step)
                if q in blocked or not self.inside(q):
                    continue
                if q in goals:
                    if goals[q] is not None and goals[q]!=step:
                        continue
                elif q in self.obstacles or q in self.ink or q in self.exits:
                    continue
                elif q in self.lines and (not allow_crossing or self.straight.get(q)!=bool(step[1])):
                    continue
                across = (-step[1],step[0])
                close = any(plus(q,across,n) in self.lines for n in (-STEP, STEP))
                push(q,step,score+5+20*(d!=step)+140*(q in self.lines)+6*close,(p,d))
        return None

    def label(self,net,tracks,taps):
        # Place the net attribute on an unambiguous piece of its own wire.
        width=text_width(net)
        all_points={p for track in tracks for p in track}
        choices=[]
        for i,track in enumerate(tracks):
            pts=corners(track,taps)
            for a,b in zip(pts,pts[1:]):
                angle=0 if a[1]==b[1] else 90
                span=distance(a,b)
                for p in segment(*sorted([a,b]))[1:-1]:
                    if p in self.lines or p in taps:
                        continue
                    ink=label_box(*p,width,angle)
                    if not self.free(ink) or ink&all_points:
                        continue
                    room=distance(p,max(a,b))
                    # Keep the text on its own straight segment, away from
                    # junction dots and elbows whenever the segment permits.
                    margin = min(room-width, span-room)
                    cost = (300 if angle else 0) + max(0, 5-margin)*10
                    cost += abs(room-(span+width)/2)
                    choices.append((cost,i,[*p,angle],ink))
        if not choices:
            raise ValueError("无安全网标位置 "+net)
        _,index,label,ink=min(choices,key=lambda c:c[0])
        self.ink.update(ink)
        return index,label

    def tree(self,net,terminals):
        for p,d in terminals:
            self.exits.discard(plus(p,d))
        def rank(pair):
            (p,d),(q,e)=pair
            axial=(p[0]==q[0] or p[1]==q[1]) and d==(-e[0],-e[1])
            return (not axial,distance(p,q),p,q)
        (p,d),(q,e)=min(combinations(terminals,2),key=rank)
        tail=plus(q,e,10)
        # A same-side return loop reserves enough room to read its net.
        span=up(5*len(net)+10) if d==e and distance(p,q)<=15 else 10
        head=plus(p,d,span)
        if span>10:
            tail=plus(q,e,span)
        first,last=segment(p,head),segment(q,tail)
        require(self.free(first[1:]+last[1:]),"引脚出口冲突 "+net)
        path=self.path((head,d),{tail:None},set(first[:-1]+last[:-1]))
        require(path,"局部路径受阻 "+net)
        tracks=[first[:-1]+path+last[-2::-1]]
        taps=set()
        remaining=[t for t in terminals if t[0] not in (p,q)]
        while remaining:
            occupied={pt for track in tracks for pt in track}
            goals={b:None for tr in tracks for a,b,c in zip(tr,tr[1:],tr[2:])
                   if (a[0]==c[0] or a[1]==c[1]) and b not in self.lines and b not in taps
                   and all(distance(b,p)>=10 for p in [tr[0],tr[-1],*taps])}
            require(goals,"无可用分支点 "+net)
            term=min(remaining,key=lambda t:min(distance(t[0],g) for g in goals))
            remaining.remove(term)
            root,direction=term
            head=plus(root,direction)
            require(self.free([head]),"分支出口冲突 "+net)
            branch=self.path((head,direction),goals,occupied-set(goals))
            require(branch,"分支路径受阻 "+net)
            taps.add(branch[-1])
            tracks.append([root]+branch)
        index,label=self.label(net,tracks,taps)
        # A junction dot alone does not bind the source wire groups. Send
        # the complete tree as one native object, with one net attribute.
        paths=[corners(track,taps) for track in tracks]
        result=wire(net,paths.pop(index),label)
        if paths:
            result["branches"]=[[v for p in path for v in p] for path in paths]
        self.routes.append(result)
        for track in tracks:
            self.lines.update(track)
            for a,b,c in zip(track,track[1:],track[2:]):
                if b in self.straight:
                    self.straight[b]=None
                elif b not in taps and (a[0]==c[0] or a[1]==c[1]):
                    self.straight[b]=a[1]==c[1]


def measured(job,pins):
    page=job["page"]
    routes=[]
    for g,frame in enumerate(page["frames"]):
        board=Board(frame)
        nets=defaultdict(list)
        for part in job["parts"].values():
            if part["group"]!=g:
                continue
            geom=pins.get(part["ref"])
            shape=page["shapes"][part["code"]]
            require(geom==list(pins_at(part,shape)),"原生引脚几何不符 "+part["ref"])
            board.reserve(part,shape,geom)
            for (x,y,side),net in zip(geom,part["pins"]):
                if net is not None:
                    nets[net].append(((x,y),VECTORS[side]))
        local=[]
        stubs=[]
        for net,terms in nets.items():
            terms.sort()
            flag=page["rails"].get(net)
            if flag or len(terms)==1:
                stubs.extend((term,net,flag) for term in terms)
            else:
                local.append((net,terms))
        for term,net,flag in sorted(stubs,key=lambda s:(bool(s[2]),s[0])):
            board.stub(net,term,flag)
        def priority(item):
            _,terms=item
            return min(distance(a,b) for (a,d),(b,e) in combinations(terms,2)),terms
        for net,terms in sorted(local,key=priority):
            board.tree(net,terms)
        routes.extend(board.routes)
    return routes
