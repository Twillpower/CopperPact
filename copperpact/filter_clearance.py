"""Cross-check new filter geometry against the saved local symbol bodies."""
from math import isfinite

from .contract import decode
from .pageguard import page_groups
from .placement import bounds, text_width
from .sheet import ensure
from .tracks import label_box, rectangle, segment
from .workspace import files_of


def native_boxes(raw,obs):
    """PART.BBOX uses local Y up. Resolve the exact Symbol UUID and part ID."""
    groups = page_groups(raw,obs["page"])
    wanted = {}
    for p in obs["parts"]:
        key = p["primitive"]
        group = groups[key]
        h,part = group[key]
        refs = [d["value"] for head,d in group.values() if head["type"]=="ATTR"
                and d.get("parentId")==key and d.get("key")=="Symbol"]
        ensure(h["type"]=="COMPONENT" and len(refs)==1 and isinstance(refs[0],str)
               and part["yAxisDirection"]=="up" and [part["x"],part["y"]]==p["at"]
               and part["rotation"]==p["rotation"] and part["isMirror"]==p["mirror"],
               "原生符号身份或坐标不符 "+p["ref"])
        wanted.setdefault((refs[0],part["partId"]),[]).append(p)
    boxes = {}
    symbol = None
    for line in raw.decode("utf-8-sig").splitlines():
        if not line.strip():
            continue
        head,_,body = line.strip().removesuffix("|").partition("||")
        h = decode(head)
        if h["type"]=="DOCHEAD":
            d = decode(body)
            symbol = d.get("uuid") if d.get("docType")=="SYMBOL" else None
        elif symbol and h["type"]=="PART" and (symbol,h["id"]) in wanted:
            box = decode(body).get("BBOX")
            ensure(type(box) is list and len(box)==4 and
                   all(type(v) in (int,float) and isfinite(v) and abs(v)<=500 for v in box)
                   and box[0]<box[2] and box[1]<box[3],"原生符号边界无效")
            for p in wanted[symbol,h["id"]]:
                ensure(p["ref"] not in boxes,"原生符号边界重复")
                boxes[p["ref"]] = bounds(p,dict(body=box))
    ensure(len(boxes)==len(obs["parts"]),"缺少已保存的符号边界")
    return boxes


def bodies(root,obs):
    raw, = [v for k,v in files_of(root).items() if k.endswith(".esch2")]
    return native_boxes(raw,obs)


def cells(boxes):
    return {p for box in boxes.values() for p in rectangle(*box)}


def verify(boxes,part,routes):
    """Check both leads, their labels and the added body with one grid of clearance."""
    fixed = cells({r:v for r,v in boxes.items() if r!=part["ref"]})
    used = rectangle(*boxes[part["ref"]])
    ensure(len(routes)==2 and [r["net"] for r in routes]==part["pins"],"缺少并联引线")
    for route in routes:
        x,y,u,v = route["line"]
        used.update(segment((x,y),(u,v)))
        a,b,angle = route["label"]
        used.update(label_box(a,b,text_width(route["net"]),angle))
    ensure(not any((x+i,y+j) in fixed for x,y in used for i in (-5,0,5) for j in (-5,0,5)),
           "新增支路与原生符号边框间距不足")
    return len(boxes)-1
