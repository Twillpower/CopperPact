"""Compare saved wire groups by physical terminals before opening a folio copy."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite

from .contract import decode, string
from .lettering import advance
from .pageguard import page_groups
from .sheet import ensure


def saved_groups(raw, page):
    """A retired wire may leave empty child records. Never hide a live duplicate."""
    if b"|||" not in raw:
        return page_groups(raw, page)
    active, lines, seen = False, [], set()
    for line in raw.decode("utf-8-sig").split("\n"):
        if not line.strip():
            continue
        head, _, payload = line.strip().removesuffix("|").partition("||")
        header = decode(head)
        kind = header["type"]
        if kind == "DOCHEAD":
            doc = decode(payload)
            active = doc.get("docType") == "SCH_PAGE" and doc.get("uuid") == page
        elif active:
            ident = header["id"]
            string(ident)
            ensure(ident not in seen, "图元身份重复或删除记录有歧义 " + ident)
            seen.add(ident)
            if not payload and line.strip().endswith("|||") and kind in ("WIRE","ATTR","LINE"):
                continue
        lines.append(line)
    return page_groups("\n".join(lines).encode("utf8"), page)


def _point(x, y):
    ensure(all(type(n) in (int,float) and abs(n)<=1_000_000 and isfinite(n) for n in (x,y)),
           "原生线段或端点坐标无效")
    return x,y


def _contains(segment, at):
    (x,y), (u,v) = segment
    return x <= at[0] <= u and y <= at[1] <= v


def _walk(graph, start):
    seen, pending = set(), [start]
    while pending:
        key = pending.pop()
        if key not in seen:
            seen.add(key)
            pending.extend(graph[key] - seen)
    return seen


@dataclass
class _Wire:
    segments: set
    points: set
    labels: list
    pins: set
    junctions: set
    net: str = ""

    def summary(self):
        return dict(segments=len(self.segments), pins=sorted(self.pins), net=self.net,
                    labels=[dict(net=n,at=list(p)) for n,p in self.labels],
                    junctions=[list(p) for p in sorted(self.junctions)])


def _wire(key, group):
    edges, labels, graph = set(), [], defaultdict(set)
    for h, v in group.values():
        kind = h["type"]
        if kind == "LINE":
            ensure(v.get("lineGroup")==key and v.get("yAxisDirection","up")=="up", "线段归属或方向不明")
            a = _point(v["startX"],v["startY"])
            b = _point(v["endX"],v["endY"])
            ensure((a[0]==b[0]) != (a[1]==b[1]), "斜线或零长线段 " + key)
            edge = tuple(sorted((a,b)))
            ensure(edge not in edges, "重复线段 " + key)
            edges.add(edge)
            graph[a].add(b)
            graph[b].add(a)
        elif kind == "ATTR" and v["key"] in ("NET","_NETLABEL_"):
            name = v.get("value")
            if name != "":
                string(name)
                ensure(v.get("parentId")==key, "网标不属于所在的原生线组 " + name)
                ensure(v.get("valueVisible") is True, "网标隐藏或可见状态不明 " + name)
                labels.append((name, _point(v["x"],v["y"])))
        elif kind not in ("WIRE","ATTR"):
            raise ValueError("线组中有未知的从属图元 " + key)
    ensure(graph and _walk(graph,next(iter(graph)))==set(graph), "空线组或组内断线 " + key)
    for name, anchor in labels:
        ensure(any(_contains(edge,anchor) for edge in edges), "网标脱离所属导线 " + name)
    return _Wire(edges, set(graph), sorted(labels), set(), set())


def _terminals(job, receipt, number, original, current):
    """Use the declared pad partition. A supported translation moves all pins equally."""
    units = receipt["units"][number-1]
    cells = job["layout"][number-1]["units"]
    ensure(len(cells)==len(units) and {c["unit"] for c in cells}==set(units), "分部几何缺失")
    pins = {}
    for cell in cells:
        unit = cell["unit"]
        owner = units[unit]
        ref, _, suffix = unit.partition(".")
        part = job["parts"][ref]
        numbers = part["units"][suffix] if suffix else part["pins"]
        body = current[owner][owner][1]
        origin = original[owner][owner][1]
        ensure([origin["x"],origin["y"]]==cell["at"] and body.get("rotation",0)==0 and
               not body.get("isMirror",False) and body.get("yAxisDirection","up")=="up",
               "器件角度或坐标基准变化 " + unit)
        x,y = _point(body["x"],body["y"])
        dx,dy = x-origin["x"], y-origin["y"]
        ensure(len(cell["pins"])==len(numbers) and {p["number"] for p in cell["pins"]}==set(numbers),
               "分部脚号不一致 " + unit)
        for pin in cell["pins"]:
            n = pin["number"]
            u,v = pin["at"]
            point = _point(u+dx,v+dy)
            ensure(point not in pins, "物理引脚重合 " + ref + "." + n)
            pins[point] = (ref+"."+n, part["pins"][n], owner)
    return pins


def _check_segments(segments, points):
    # An orthogonal crossing alone is not a junction. Every T or pin contact
    # must be explicitly split. Interior endpoints also expose collinear overlap.
    rows, cols = defaultdict(list), defaultdict(list)
    for x,y in sorted(points):
        rows[y].append(x)
        cols[x].append(y)
    for (x,y),(u,v) in segments:
        values,a,b = (rows[y],x,u) if y==v else (cols[x],y,v)
        i = bisect_right(values,a)
        ensure(i < len(values) and values[i]==b, f"引脚或结点在线段中部，或共线重叠 {(x,y)}–{(u,v)}")


def _graph(groups, pins):
    wires, edges = {}, set()
    owners, degree = defaultdict(set), defaultdict(int)
    for key, group in groups.items():
        if group[key][0]["type"] != "WIRE":
            continue
        wire = wires[key] = _wire(key, group)
        ensure(not edges.intersection(wire.segments), "不同线组存在重复线段 " + key)
        edges.update(wire.segments)
        for edge in wire.segments:
            for point in edge:
                owners[point].add(key)
                degree[point] += 1
    _check_segments(edges, set(owners) | set(pins))
    for point,(pin,net,_) in pins.items():
        if net is not None:
            ensure(point in owners, "必连引脚断开 " + pin + " / " + net)
        else:
            ensure(point not in owners, "接入不连接脚 " + pin)
    graph = defaultdict(set)
    for point, keys in owners.items():
        for key in keys:
            graph[key].update(keys)
            if point in pins:
                wires[key].pins.add(pins[point][0])
            if degree[point] + int(point in pins) >= 3:
                wires[key].junctions.add(point)
    visited = set()
    for key in wires:
        if key in visited:
            continue
        component = _walk(graph, key)
        visited.update(component)
        nodes = {p for k in component for p in wires[k].points}
        labels = [(name,p) for k in component for name,p in wires[k].labels]
        names = {name for name,_ in labels}
        ensure(names, "未命名的独立导线 " + key)
        ensure(len(names)==1, "同一结点异网短接 " + " / ".join(sorted(names)))
        net = next(iter(names))
        contacts = nodes & pins.keys()
        ensure(contacts, "孤立导线没有物理引脚 " + net)
        for point in sorted(contacts):
            pin,wanted,_ = pins[point]
            ensure(wanted==net, f"物理引脚错网 {pin}，预期 {wanted}，实际 {net}")
        # A named stub may put its label along its length instead of at its end.
        tips = {p for p in nodes if degree[p]==1 and p not in contacts}
        ensure(len(tips)<=len(labels) and
               (len(contacts)==1 or tips <= {p for _,p in labels}), "未接分支 " + net)
        for k in component:
            wires[k].net = net
    return wires, owners


def _interval(edge):
    (x,y),(u,v) = edge
    return (("x",x),y,v) if x==u else (("y",y),x,u)


def _match(old, new):
    """Track ID changes by physical pads and retained lengths, never by name alone."""
    lines, contacts = defaultdict(list), defaultdict(set)
    for k, wire in new.items():
        for edge in wire.segments:
            axis,lo,hi = _interval(edge)
            lines[axis].append((lo,hi,k))
        for pin in wire.pins:
            contacts[pin].add(k)
    links, reverse = defaultdict(set), defaultdict(set)
    for key, wire in old.items():
        if key in new:
            links[key].add(key)
        for pin in wire.pins:
            links[key].update(contacts[pin])
        for edge in wire.segments:
            axis,lo,hi = _interval(edge)
            for start,stop,k in lines[axis]:
                if max(lo,start)<min(hi,stop) and new[k].net==wire.net:
                    links[key].add(k)
        for k in links[key]:
            reverse[k].add(key)
    return links, reverse


def text_conflicts(groups, protected, texts):
    """A shorter replacement must still avoid manually routed or locked geometry."""
    boxes = []
    for key in protected:
        group = groups.get(key)
        if not group or group[key][0]["type"]!="WIRE":
            continue
        for h,v in group.values():
            if h["type"]=="LINE":
                x,y,u,w = (v[k] for k in ("startX","startY","endX","endY"))
                boxes.append((key,min(x,u),min(y,w),max(x,u),max(y,w)))
            if h["type"]=="ATTR" and v.get("valueVisible") and v.get("value"):
                x,y = v["x"],v["y"]
                size = v.get("fontSize") or 8
                span = max(size,advance(v["value"])*size/7)
                dx,dy = (span,size) if v.get("rotation",0)%180==0 else (size,span)
                boxes.append((key,x-dx,y-dy,x+dx,y+dy))
    if not boxes:
        return
    for text in texts:
        if not text["editable"]:
            continue
        key = text["id"]
        size = groups[key][key][1].get("fontSize") or 10
        x,y = text["x"],text["y"]
        right,top = x+advance(text["text"])*size/7, y+size*1.25
        hits = {k for k,l,b,r,t in boxes if l<=right+3 and r>=x-3 and b<=top+3 and t>=y-3}
        if hits:
            text.update(editable=False, wire_conflicts=sorted(hits))


def _electrical(group):
    """Only changes that can move or reassign a pin require a new page graph."""
    body = next(v for h,v in group.values() if h["type"]=="COMPONENT")
    return tuple(body.get(k) for k in ("x","y","rotation","isMirror","yAxisDirection"))


def _nc(group):
    return {k:v for k,(h,v) in group.items() if h["type"]=="ATTR" and v.get("key")=="NO_CONNECT"}


def _compare(job, receipt, number, old, new, locked, deltas, net_pages):
    before = _terminals(job, receipt, number, old, old)
    after = _terminals(job, receipt, number, old, new)
    start, initial = _graph(old,before)
    end, final = _graph(new,after)
    for owner in locked:
        if owner in start:
            points = start[owner].points
        else:
            points = {point for point,(_,_,item) in before.items() if item==owner}
        ensure(all(initial.get(p)==final.get(p) for p in points), "锁定对象连接关系变化 " + owner)
    links, reverse = _match(start,end)
    affected = {number}
    nets, edits = set(), []
    for row in deltas:
        key = row["id"]
        if row["type"] != "WIRE":
            continue
        a,b = start.get(key),end.get(key)
        events = []
        if not a or not b:
            events.append("added" if b else "deleted")
        else:
            if a.segments!=b.segments:
                events.append("reshaped")
            if a.labels!=b.labels:
                events.append("labels")
            if a.junctions!=b.junctions:
                events.append("branches")
        if len(links[key])>1:
            events.append("split")
        if len(reverse[key])>1:
            events.append("merged")
        info = dict(id=key, events=events or ["attributes"], original=a.summary() if a else None,
                    current=b.summary() if b else None, successors=sorted(links[key]),
                    predecessors=sorted(reverse[key]))
        row["wire"] = info
        row["nets"] = sorted({w.net for w in (a,b) if w})
        for net in row["nets"]:
            affected.update(net_pages.get(net,()))
        nets.update(row["nets"])
        row["affected_pages"] = sorted({number} | {n for net in row["nets"] for n in net_pages.get(net,())})
        edits.append(info)
    return dict(page=number, nets=sorted(nets), affected_pages=sorted(affected), wires=edits,
                old_junctions=[list(p) for p in sorted({p for w in start.values() for p in w.junctions})],
                junctions=[list(p) for p in sorted({p for w in end.values() for p in w.junctions})],
                physical_pins=len(after), unnamed_groups=sorted(k for k,w in end.items() if not w.labels))


def inspect_wires(job, receipt, number, old, new, locked, deltas, net_pages):
    """Reject unsafe manual geometry while leaving every source file untouched."""
    inspect = False
    try:
        for row in deltas:
            key,kind = row["id"], row["type"]
            # Check detached and misparented records even if no wire moved.
            for group in (old.get(key, {}), new.get(key, {})):
                for h,v in group.values():
                    if h["type"]=="ATTR" and v["key"] in ("NET","_NETLABEL_"):
                        ensure(kind=="WIRE" and v.get("parentId")==key, "网标归属不明 " + key)
                    if h["type"]=="ATTR" and v["key"]=="NO_CONNECT":
                        ensure(kind=="COMPONENT", "不连接标记归属不明 " + key)
            if kind=="WIRE":
                inspect = True
            elif kind=="COMPONENT" and key in old and key in new:
                ensure(_nc(old[key])==_nc(new[key]), "不连接标记变化 " + key)
                if _electrical(old[key])!=_electrical(new[key]):
                    inspect = True
            elif kind in ("BUS","PIN","LINE"):
                raise ValueError("不能确认新增或变化的连接对象 " + key)
        if inspect:
            return _compare(job, receipt, number, old, new, locked, deltas, net_pages)
    except (ValueError,TypeError,IndexError,KeyError) as err:
        return dict(page=number, error=f"图页 {number} 人工改线无法确认 · {err}")
    return None
