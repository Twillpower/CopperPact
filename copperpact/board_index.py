"""Replace an explicitly identified end-pin divider with an external index on the same pin."""

from math import ceil

from .contract import fields, string
from .footprint_ink import _read
from .sheet import ensure


def requests(board, rows):
    ensure(type(rows) is list and 1 <= len(rows) <= 64, "需要首脚丝印修订明细")
    result = {}
    for row in rows:
        ensure(type(row) is dict, "首脚丝印修订需要对象")
        fields(row, {"ref", "pin", "outline", "divider", "side", "rise"} | (row.keys() & {"winding"}))
        ensure("winding" not in row or row["winding"] == "cw", "外框行笔方向无效")
        for k in ("ref", "pin", "outline", "divider"):
            string(row[k])
        ref, pin = row["ref"], row["pin"]
        ensure(ref not in result and row["outline"] != row["divider"] and
               row["side"] in ("+y", "-y") and type(row["rise"]) is int and 0 < row["rise"] <= 2000,
               "首脚丝印修订重复或参数无效")
        pads = [p for p in board["pads"] if p["ref"] == ref]
        ensure(len(pads) >= 2 and all(p["drill"] > 0 and p["size"][0] == p["size"][1] and
               p["shape"] == ("rect" if p["pin"] == pin else "circle") for p in pads)
               and sum(p["pin"] == pin for p in pads) == 1, "需要唯一方盘和同排圆盘")
        result[ref] = row
    return result


def _points(body):
    ink = _read("POLY", body)
    path = body["path"]
    ensure(all(not arc for _, _, arc in ink.edges), "仅支持直线外框和分隔线")
    return [tuple(path[i:i+2]) for i in [0, *(j for _, j, _ in ink.edges)]]


def revise(rows, pads, request, settings):
    """Local horizontal single row. Validate the complete original motif before moving it."""
    frame, separator = request["outline"], request["divider"]
    bodies = {key: body for kind, key, body in rows if kind == "POLY"}
    ensure(len(rows) == 2 and set(bodies) == {frame, separator}, "外框或分隔线不唯一")
    border, line = bodies[frame], bodies[separator]
    points, ends = _points(border), _points(line)
    xs, ys = zip(*points)
    l, b, r, t = min(xs), min(ys), max(xs), max(ys)
    ensure(len(ends) == 2 and ends[0][0] == ends[1][0] and {v for _, v in ends} == {b, t} and
           l < ends[0][0] < r and points[0] == points[-1] and
           {(l,b), (l,t), (r,t), (r,b)} <= set(points) and
           all((x == u and x in (l,r)) or (y == v and y in (b,t))
               for (x,y), (u,v) in zip(points, points[1:])) and
           abs(sum(abs(x-u)+abs(y-v) for (x,y),(u,v) in zip(points,points[1:])) -
               2*(r-l+t-b)) < 1e-7, "分隔线须贯穿完整矩形外框")
    centers = {pin: (a+c)/2 for pin, (a, _, c, _) in pads.items()}
    owner = request["pin"]
    split = ends[0][0]*25.4
    anchor = centers[owner]
    ensure(len({y+v for _,y,_,v in pads.values()}) == 1 and len(set(centers.values())) == len(pads) and
           all(l*25.4 < x < r*25.4 and b*25.4 < (pads[k][1]+pads[k][3])/2 < t*25.4 and
               (anchor-split)*(x-split) < 0 for k,x in centers.items() if k != owner) and
           l*25.4 < anchor < r*25.4, "分隔线未独立标识指定端脚")
    # Keep the original stroke widths. Round the envelope outwards to a
    # thousandth of a mil, with extra room for coordinate quantisation.
    rise = request["rise"]
    ensure(all(settings["width"] <= item["width"]*25.4 <= rise/1.5 for item in (border,line))
           and rise*2 < min(abs(x-anchor) for k,x in centers.items() if k != owner),
           "首脚标记过小或侵入相邻脚范围")
    guard = settings["mask"] + settings["gap"] + 30 + max(border["width"],line["width"])*12.7

    def out(v):
        return ceil(v*1000/25.4)/1000

    l = min(l, -out(guard-min(p[0] for p in pads.values())))
    b = min(b, -out(guard-min(p[1] for p in pads.values())))
    r = max(r, out(guard+max(p[2] for p in pads.values())))
    t = max(t, out(guard+max(p[3] for p in pads.values())))
    side, sign = (b, -1) if request["side"] == "-y" else (t, 1)
    x, delta = round(anchor/25.4, 6), round(rise/25.4, 6)
    ensure(l < x-delta < x+delta < r, "三角标记超过外框")
    # Winding is part of the proposed source, never a reverse-match exception.
    border_path = ([l,b,"L",l,t,r,t,r,b,l,b] if request.get("winding") == "cw" else
                   [l,b,"L",r,b,r,t,l,t,l,b])
    paths = {frame: border_path,
             separator: [x-delta,side,"L",x,side+sign*delta,x+delta,side]}
    return [(kind, key, dict(body, path=paths[key])) for kind,key,body in rows]


def projected(board, changes, indexes):
    from .ink_output import _edges
    parts = {p["ref"]:p for p in board["parts"]}
    result = []
    for ref, request in requests(board, indexes).items():
        strokes = []
        for key in ("outline", "divider"):
            matched = [c["after"] for c in changes if c["refs"] == [ref] and c["id"] == request[key]]
            ensure(len(matched) == 1, "缺少批准范围的首脚标识图元")
            item = matched[0]
            for a, b, _, arc in _edges(parts[ref], item["path"]):
                ensure(not arc, "首脚外框和标记必须为直线")
                strokes.append([item["width"]*25.4, *a, *b])
        ensure(len(strokes) == 6, "首脚框线不完整")
        result.append(dict(ref=ref, pin=request["pin"], strokes=strokes))
    return result
