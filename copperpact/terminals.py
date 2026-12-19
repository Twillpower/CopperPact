"""Protect physical wire segments and the saved net attributes during a local move."""
from collections import defaultdict
import re

from .sheet import ensure
from .pageguard import device_attributes, page_groups
from .native_locks import stable_locks
from .placement import bounds, pins_at, text_width
from .tracks import Board, VECTORS, flag_box, label_box, segment
from .workspace import files_of


def edges(line):
    """Canonical, unordered segment pairs. Retain duplicates and all junction splits."""
    ensure(line and len(line) % 4 == 0, "导线分段不完整")
    return sorted(tuple(sorted((tuple(line[i:i+2]), tuple(line[i+2:i+4]))))
                  for i in range(0, len(line), 4))


def crossings(obs):
    """Interior crossings only. Endpoint touches and overlaps are checked by leads()."""
    horizontal, vertical = [], []
    for wire in obs["wires"]:
        for a, b in edges(wire["line"]):
            bucket = horizontal if a[1] == b[1] else vertical
            bucket.append((a, b, wire["id"]))
    return sorted((i,j,c[0],a[1]) for a,b,i in horizontal for c,d,j in vertical
                  if a[0] < c[0] < b[0] and c[1] < a[1] < d[1])


def page_records(raw, page):
    yield from _records(page_groups(raw,page))


def _records(groups):
    for owner,group in groups.items():
        for key,(header,item) in group.items():
            yield owner,header["type"],key,item


def saved_guard(folder, obs):
    data = files_of(folder)
    raw = next(v for k,v in data.items() if k.endswith(".esch2"))
    return guard_from_page(raw, obs)


def displayed_name(group, owner, item, defaults):
    """Read a single literal reference from this component only. Never evaluate expressions."""
    if item.get("keyVisible") or item.get("fontSize") is not None:
        return None
    attrs = defaultdict(list)
    for header,data in group.values():
        if header["type"]=="ATTR" and data.get("parentId")==owner:
            attrs[data["key"]].append(data.get("value"))
    device = attrs.get("Device",[])
    fallback = defaults.get(device[0],{}) if len(device)==1 and type(device[0]) is str else {}
    def resolve(key):
        rows = attrs.get(key,[])
        if len(rows)>1:
            return None
        return rows[0] if rows and rows[0] is not None else fallback.get(key)
    expr = resolve("Name")
    if not isinstance(expr,str):
        return None
    match = re.fullmatch(r"=\{([^{}\r\n]+)\}",expr)
    value = resolve(match[1]) if match else expr
    if isinstance(value,str) and value.strip() and value.isprintable() and not value.startswith("="):
        return value
    return None


def guard_from_page(raw, obs):
    """Only stable properties survive an editor save. LINE IDs can be regenerated."""
    wires = {w["id"]:w for w in obs["wires"]}
    parts = {p["primitive"]:p for p in obs["parts"]}
    groups = page_groups(raw,obs["page"])
    defaults = device_attributes(raw)
    guard = stable_locks(groups)
    paths, labels = defaultdict(list), {}
    blank = {}
    names = {}
    visible = {}
    wire_ids, component_ids = set(), set()
    for owner, kind, key, item in _records(groups):
        if kind == "WIRE":
            ensure(key in wires, "导线身份异常")
            wire_ids.add(key)
        elif kind == "COMPONENT":
            component_ids.add(key)
        elif kind == "LINE":
            ident = item["lineGroup"]
            ensure(ident in wires, "线段没有所属导线")
            paths[ident].extend(item[k] for k in ("startX","startY","endX","endY"))
        elif kind == "ATTR" and item["key"] == "NET":
            ident = item["parentId"]
            if item.get("value") == "":
                # Dragging an unnamed power stub can create an empty NET child
                # without an explicit lock. Never authorize writes to its group.
                ensure(ident in wires and wires[ident]["net"] == "" and ident not in blank
                       and item.get("keyVisible") is False and type(item.get("valueVisible")) is bool,
                       "空网标重复、显示键名或归属不符")
                blank[ident] = key
                continue
            ensure(ident in wires and ident not in labels and item["value"] == wires[ident]["net"]
                   and item.get("valueVisible") is True,
                   "网标缺失、重复或归属不符")
            labels[ident] = dict(id=key, net=item["value"], at=[item["x"],item["y"]],
                                 rotation=item["rotation"], align=item.get("align"))
        elif kind == "ATTR" and item.get("parentId") in parts and item["key"] in ("Designator","Name"):
            ident = item["parentId"]
            x,y = parts[ident]["at"]
            attr = item["key"]
            if attr=="Name":
                value = displayed_name(groups[owner],ident,item,defaults)
                if value is not None:
                    names[ident] = value
            fields = visible.setdefault(ident,{})
            ensure(attr not in fields and item.get("valueVisible") is True, "器件标注缺失或重复")
            fields[attr] = dict(id=key, offset=[item["x"]-x,item["y"]-y],
                                rotation=item.get("rotation",0), align=item.get("align"))
    ensure(wires.keys() == wire_ids and parts.keys() <= component_ids and visible.keys() == parts.keys()
           and all(set(fields) == {"Designator","Name"} for fields in visible.values()),
           "缺少器件或导线原生证据")
    ensure(labels.keys() == {i for i,w in wires.items() if w["net"]}, "网标集合变化")
    for ident, wire in wires.items():
        ensure(edges(paths[ident]) == edges(wire["line"]), "原生线段与回读不一致")
    check_anchors(obs, labels)
    guard.update(labels=labels,attributes=visible,display_names=names)
    if blank:
        guard["blank_net"] = blank
    return guard


def check_anchors(obs, labels):
    for wire in obs["wires"]:
        label = labels.get(wire["id"])
        if label is None:
            ensure(not wire["net"], "有名导线缺少网标")
            continue
        x,y = label["at"]
        ensure(label["net"] == wire["net"] and any(
            a[0] <= x <= b[0] and a[1] <= y <= b[1] for a,b in edges(wire["line"])),
            "移动会使网标脱离导线 " + wire["net"])


def ends(obs):
    result = defaultdict(list)
    for wire in obs["wires"]:
        line = wire["line"]
        for i in range(0,len(line),4):
            a,b = line[i:i+2],line[i+2:i+4]
            result[tuple(a)].append((wire["id"], i, b))
            result[tuple(b)].append((wire["id"], i+2, a))
    return result


def occupied(job, obs, guard):
    """Reserve actual saved text offsets, including manual adjustments."""
    page = job["page"]
    parts = {p["ref"]:p for p in obs["parts"]}
    ink, symbols, ports = set(), set(), set()
    for group,frame in enumerate(page["frames"]):
        board = Board(frame)
        for part in job["parts"].values():
            if part["group"] != group:
                continue
            shape = page["shapes"][part["code"]]
            owner = parts[part["ref"]]["primitive"]
            raw = guard["attributes"][owner]
            display = guard.get("display_names",{}).get(owner,part["binding"]["name"])
            x,y = part["at"]
            anchors = []
            for name,value in (("Designator",part["ref"]),("Name",display)):
                field = raw[name]
                ensure(field["rotation"] == 0 and field["align"] in (None,"LEFT_BOTTOM","RIGHT_BOTTOM"),
                       "无法估算手调标注范围 " + part["ref"])
                u,v = field["offset"]
                if field["align"] == "RIGHT_BOTTOM":
                    u -= text_width(value)
                anchors.append((x+u,y+v))
            shown = dict(part,binding=dict(part["binding"],name=display))
            board.reserve(shown,shape,list(pins_at(part,shape)),anchors=anchors)
        ink.update(board.ink)
        symbols.update(board.symbols)
        ports.update(board.ports)
    ensure(ink.isdisjoint(symbols), "器件标注覆盖符号或引脚")
    return ink, symbols, ports


def side_entries(job, obs):
    """Allow a saved lead along its own outer pin face, never through a body.

    The symbol envelope includes empty space beside pin tips. A native drag
    can put the first elbow in that space. Limit the exception to that exact
    segment and its own envelope. Keep the full obstacle for all new paths.
    """
    terms = ends(obs)
    allowed = {}
    for part in job["parts"].values():
        shape = job["page"]["shapes"][part["code"]]
        l,b,r,t = bounds(part,shape)
        pins = list(pins_at(part,shape))
        for x,y,side in pins:
            here = (x,y)
            if len(terms[here]) != 1:
                continue
            key,_,next_point = terms[here][0]
            dx,dy = VECTORS[side]
            def depth(u,v):
                return (u-x)*dx+(v-y)*dy
            if (depth(*next_point)!=0 or max(depth(l,b),depth(r,t))>=0
                    or any(depth(u,v)>0 for u,v,_ in pins)):
                continue
            left,right = min(l,*(p[0] for p in pins)),max(r,*(p[0] for p in pins))
            bottom,top = min(b,*(p[1] for p in pins)),max(t,*(p[1] for p in pins))
            edge = tuple(sorted((here,tuple(next_point))))
            allowed[key,edge] = {(u,v) for u,v in segment(*edge)
                                 if left<=u<=right and bottom<=v<=top}
            tip = tuple(next_point)
            if tip in allowed[key,edge] and len(terms[tip]) == 2:
                for other,_,end in terms[tip]:
                    if other == key and depth(*end)>0:
                        allowed[key,tuple(sorted((tip,tuple(end))))] = {tip}
    return allowed


def check_clearance(job, obs, guard):
    check_tracks(obs, guard["labels"], job["page"]["rails"], *occupied(job, obs, guard),
                 side=side_entries(job,obs))


def mark_cells(obs, labels, rails):
    marks = flag_cells(obs,labels,rails)
    for label in labels.values():
        marks.update(label_box(*label["at"],text_width(label["net"]),label["rotation"]))
    return marks


def flag_cells(obs, labels, rails):
    marks = set()
    # A free end on an unnamed stub is a flag. A branch without its
    # own NET attribute has no free end and must not acquire a flag.
    terminals = ends(obs)
    pins = {tuple(p):net for part in obs["parts"] for p,net in zip(part["points"],part["pins"])}
    names = {rows[0][0]:pins[p] for p,rows in terminals.items() if p in pins and len(rows)==1}
    for point,rows in terminals.items():
        if len(rows)==1 and point not in pins and rows[0][0] not in labels:
            net = names.get(rows[0][0])
            ensure(net in rails, "无法核实电源标记")
            marks.update(flag_box(*point,text_width(net),rails[net]))
    return marks


def check_tracks(obs, labels, rails, ink, symbols, ports, *, side=None):
    marks = mark_cells(obs, labels, rails)
    paths = set()
    forbidden = symbols - ports
    for wire in obs["wires"]:
        for edge in edges(wire["line"]):
            points = segment(*edge)
            exception = side.get((wire["id"],edge),set()) if side else set()
            ensure(not forbidden.intersection(points) - exception, "引线穿过器件")
            paths.update(points)
    ensure(not paths & ink, "引线与器件标注重叠")
    ensure(not marks & (symbols | ink | paths), "网标或电源标记被遮挡")


def slide(wire, offset, point, fixed, delta, extended):
    x,y = point
    u,v = fixed
    dx,dy = delta
    ensure((x == u and dx == 0) or (y == v and dy == 0), "只支持沿原引线末段移动")
    a,b = x+dx,y+dy
    length = abs(a-u)+abs(b-v)
    maximum = max(75,abs(x-u)+abs(y-v)) if extended else 75
    ensure((a-u)*(x-u)+(b-v)*(y-v)>0 and 5 <= length <= maximum, "引线长度或方向越界")
    wire["line"][offset:offset+2] = [a,b]
