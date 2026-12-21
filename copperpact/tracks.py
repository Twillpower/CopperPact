"""Orthogonal in-frame routing. Internal points use a 5-unit lattice."""
from collections import defaultdict
from heapq import heappush, heappop, nsmallest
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
    # Keep the connection point free. The power name is above the cap, not
    # beside the whole stem. Analog ground tapers to a point 20 units below.
    if flag=="Power":
        half=max(5,width/2+2)
        return rectangle(x-5,y+2,x+5,y+9) | rectangle(x-half,y+10,x+half,y+19)
    if flag=="AnalogGround":
        return {(x+dx,y-depth) for depth,span in ((5,0),(10,10),(15,5),(20,0))
                for dx in range(-span,span+1,STEP)}
    return rectangle(x-10,y-20,x+10,y-1)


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
            from .lettering import advance
            if anchors is None:
                anchors = attributes(part, shape)
            require(len(anchors)==2, "器件标注缺失 " + part["ref"])
            fields = set()
            for (x, y), value in zip(anchors, (part["ref"], part["binding"]["name"])):
                # A right-aligned field has a fixed edge on the grid. For a
                # left-aligned field round only once when rasterizing its ink.
                end = x + (text_width(value) if part.get("label_side")=="left" else advance(value))
                require(self.inside((x,y)) and self.inside((end,y+9)),
                        "器件标注越出功能区 " + part["ref"])
                ink = rectangle(x-1, y, end+1, y+9)
                require(all(ink.isdisjoint(taken) for taken in (self.ink,self.symbols,symbol,fields)),
                        "器件标注重叠 " + part["ref"])
                fields.update(ink)
            self.ink.update(fields)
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
            if ink.isdisjoint(self.symbols) and ink.isdisjoint(steps) and self.free(steps|ink):
                self.lines.update(steps|{p})
                self.ink.update(ink)
                self.routes.append(wire(net,pts,label,flag if not label else None))
                return
        raise ValueError("标签越出或遮挡 "+net+" "+str(p))

    def path(self,start,goals,blocked,*,finish=None,nearby=()):
        # Prefer a clear route. A crossing may be used only if a full
        # no-crossing search failed and both segments continue straight.
        clear = self.search(start, goals, blocked, False, finish, nearby)
        if clear or not self.straight:
            return clear
        return self.search(start, goals, blocked, True, finish, nearby)

    def search(self, start, goals, blocked, allow_crossing, finish=None, nearby=()):
        # State includes entering direction. A turn costs about four grid
        # steps. Cross only a straight interior, never a corner or junction.
        if not goals or start[0] in blocked or not self.free([start[0]]):
            return None
        # Distance to the bounding box is a lower bound for every tap. An
        # approach pointing away from a required axis needs an extra turn.
        xs,ys=zip(*goals)
        left,bottom,right,top=min(xs),min(ys),max(xs),max(ys)
        serial=count()
        todo=[]
        cost={}
        parent={}
        def push(p,d,score,prev):
            if score<cost.get((p,d),float("inf")):
                x,y=p
                dx,dy=max(left-x,0,x-right),max(bottom-y,0,y-top)
                toward = ((x<left and d[0]>0) or (x>right and d[0]<0)
                          or (y<bottom and d[1]>0) or (y>top and d[1]<0))
                turns = int(bool(dx and dy)) + int(bool(dx or dy) and not toward)
                estimate=dx+dy+20*turns
                cost[p,d]=score
                parent[p,d]=prev
                heappush(todo,(score+estimate,estimate,next(serial),p,d))
        push(start[0],start[1],0,None)
        while todo:
            total,estimate,_,p,d=heappop(todo)
            score=total-estimate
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
                if (q in blocked or not self.inside(q) or q in self.obstacles
                        or q in self.ink or q in self.exits):
                    continue
                if q in goals and goals[q] is not None and goals[q]!=step:
                    continue
                if q in self.lines and (not allow_crossing or q in goals
                                        or self.straight.get(q)!=bool(step[1])):
                    continue
                across = (-step[1],step[0])
                close = any(r in self.lines or (r in nearby and q not in goals)
                            for r in (plus(q,across),plus(q,across,-STEP)))
                turns = (d!=step) + (q in goals and finish is not None and step!=finish)
                push(q,step,score+STEP+20*turns+140*(q in self.lines)+6*close,(p,d))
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
                run=segment(*sorted([a,b]))
                for pos,p in enumerate(run[1:-1],1):
                    if p in self.lines or p in taps:
                        continue
                    ink=label_box(*p,width,angle)
                    if not self.free(ink) or ink&all_points or ink&self.symbols:
                        continue
                    # A crossing or junction underneath the word can make the
                    # association ambiguous even when its glyphs clear the wire.
                    if any(q in taps or q in self.lines for q in run[pos:pos+width//STEP+1]):
                        continue
                    room=distance(p,max(a,b))
                    # Keep the text on its own straight segment, away from
                    # junction dots and elbows whenever the segment permits.
                    margin = min(room-width, span-room)
                    cost = (margin < 0, bool(angle), margin < STEP, abs(room-(span+width)/2))
                    choices.append((cost,i,[*p,angle],ink))
        if not choices:
            raise ValueError("无安全网标位置 "+net)
        _,index,label,ink=min(choices,key=lambda c:c[0])
        self.ink.update(ink)
        return index,label

    def _grow(self,net,terminals,pair):
        """Try a trunk and join one new leaf at a time without changing the board."""
        (p,d),(q,e)=pair
        tail=plus(q,e,10)
        # A same-side return loop reserves enough room to read its net.
        span=up(5*len(net)+10) if d==e and distance(p,q)<=15 else 10
        head=plus(p,d,span)
        if span>10:
            tail=plus(q,e,span)
        first,last=segment(p,head),segment(q,tail)
        require(self.free(first[1:]+last[1:]),"引脚出口冲突 "+net)
        pins={point for point,_ in terminals}
        path=self.path((head,d),{tail:None},pins|set(first[:-1]+last[:-1]),finish=(-e[0],-e[1]))
        require(path,"局部路径受阻 "+net)
        tracks=[first[:-1]+path+last[-2::-1]]
        occupied=set(tracks[0])
        require(len(occupied)==len(tracks[0]) and occupied & pins == {p,q},"主线重叠 "+net)
        taps=set()
        remaining=[t for t in terminals if t[0] not in (p,q)]
        while remaining:
            goals={b:None for tr in tracks for a,b,c in zip(tr,tr[1:],tr[2:])
                   if (a[0]==c[0] or a[1]==c[1]) and b not in self.lines and b not in taps
                   and all(distance(b,p)>=10 for p in [tr[0],tr[-1],*taps])}
            require(goals,"无可用分支点 "+net)
            def nearest(term):
                exit_point=plus(*term)
                return min(distance(exit_point,g) for g in goals)
            term=min(remaining,key=nearest)
            remaining.remove(term)
            root,direction=term
            head=plus(root,direction)
            require(self.free([head]),"分支出口冲突 "+net)
            branch=self.path((head,direction),goals,(occupied-set(goals))|pins,nearby=occupied)
            require(branch,"分支路径受阻 "+net)
            require(len(set(branch))==len(branch) and set(branch)&occupied=={branch[-1]},
                    "分支重叠 "+net)
            taps.add(branch[-1])
            tracks.append([root]+branch)
            occupied.update(tracks[-1])
        return tracks,taps

    def _choose_tree(self,net,terminals):
        def rank(pair):
            (p,d),(q,e)=pair
            span=distance(p,q)
            axial=plus(p,d,span)==q and d==(-e[0],-e[1])
            return (not axial,span,p,q)
        # Compare complete trees, not just the cheapest first pair. Bound retries
        # on large nets and stop early for a simple unobstructed spine.
        limit=6 if len(terminals)<=6 else 2
        pairs=nsmallest(limit,combinations(terminals,2),key=rank)
        best=None
        for pair in pairs:
            try:
                tracks,taps=self._grow(net,terminals,pair)
                bends=sum(len(corners(t))-2 for t in tracks)
                length=sum((len(t)-1)*STEP for t in tracks)
                crossed=sum(p in self.lines for t in tracks for p in t)
                score=(crossed,length+20*bends,bends)
                if best and score>=best[0]:
                    continue
                # Label placement reserves ink. Keep only the winning footprint.
                ink=self.ink
                self.ink=ink.copy()
                try:
                    _,label=self.label(net,tracks,taps)
                    added=self.ink-ink
                finally:
                    self.ink=ink
                best=score,tracks,taps,label,added
                if not crossed and not rank(pair)[0] and bends<=len(terminals)-2:
                    break
            except ValueError as exc:
                error=exc
        if not best:
            raise error
        _,tracks,taps,label,added=best
        self.ink.update(added)
        return tracks,taps,label

    def tree(self,net,terminals):
        terminals=sorted(terminals)
        require(len({p for p,_ in terminals})==len(terminals)>=2,"缺少端点或端点重合 "+net)
        require(all(self.inside(p) and all(n%STEP==0 for n in p) and d in VECTORS.values()
                    for p,d in terminals),"端点越界、偏离网格或方向无效 "+net)
        exits=self.exits & {plus(p,d) for p,d in terminals}
        self.exits.difference_update(exits)
        try:
            tracks,taps,label=self._choose_tree(net,terminals)
        except ValueError:
            self.exits.update(exits)
            raise
        # A junction dot alone does not bind the source wire groups. Send
        # the complete tree as one native object, with one net attribute.
        # Preserve attachment order even if the label fits best on a branch.
        trunk,*paths=[corners(track,taps) for track in tracks]
        result=wire(net,trunk,label)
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
    shared=set()
    for role,index in page.get("supply_tree",[]):
        part=job["parts"][role]
        shared.add((part["group"],part["pins"][index]))
    if shared:
        require(len(shared)==1,"共用取电端不在同一网络和功能区")
        group,name=next(iter(shared))
        actual={(role,i) for role,p in job["parts"].items() if p["group"]==group
                for i,net in enumerate(p["pins"]) if net==name}
        require(name in page["rails"] and len(actual)>=3 and
                actual=={tuple(x) for x in page["supply_tree"]},"供电树含未指定的端点")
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
            if (g,net) in shared:
                local.append((net,terms))
            elif flag or len(terms)==1:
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
