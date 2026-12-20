"""Route measured circuits and support older inputs without symbol geometry."""
from .layout import require


def preview_routes(job):
    from .placement import pins_at
    shapes = job["page"]["shapes"]
    return route(job, {p["ref"]:list(pins_at(p,shapes[p["code"]]))
                       for p in job["parts"].values()})


def route(job, pins):
    parts, page = job["parts"], job["page"]
    if page.get("modular"):
        from .module_sheet import routes
        return routes(job,pins)
    if page.get("style") in ("functional.v2", "functional.v3"):
        from .tracks import measured
        return measured(job, pins)
    result, ends = [], []
    for key, part in parts.items():
        geom = pins.get(part["ref"], [])
        require(len(geom) == len(part["pins"]), "引脚几何不完整")
        for i, net in enumerate(part["pins"]):
            if net is not None:
                x, y, side = geom[i]
                ends.append((part["group"], net, x, y, side, key))

    def emit(g, net, line, label=None, flag=None):
        x, y, w, h = page["frames"][g]["box"]
        for u,v in zip(line[::2],line[1::2]):
            require(x < u < x+w and y-h < v < y-25, "引线越出功能区 " + net)
        if label:
            a,b,rotation = label
            extent = (9*len(net)+1)//2
            # Native horizontal text grows to the right even on a left-facing pin.
            require((a+extent < x+w if rotation in (0,180) else b+extent < y-25),
                    "标签越出功能区 " + net)
        result.append(dict(net=net, line=line, label=label, flag=flag))

    # A close pair can share one wire, even when the net continues in another block.
    # Use monotonically ordered tracks for parallel buses to avoid crossing segments.
    def clearance(name):
        # The native label is left-aligned even when the anchor faces west.
        return 5*((len(name)*9+28)//10)
    used = set()
    for i,(g,net,x,y,side,key) in enumerate(ends):
        if i in used or net in page["rails"]:
            continue
        for j,(block,name,u,v,other,peer) in enumerate(ends):
            if i == j or j in used or block != g or name != net:
                continue
            if side == "right" and other == "left" and 40 <= u-x <= 120 and abs(y-v) <= 25:
                mid = (x+u)//10*5 + (-5 if (y > parts[key]["at"][1]) == (v>y) else 5)
                emit(g,net,[x,y,u,v] if y==v else [x,y,mid,y,mid,v,u,v])
            elif key == peer and side == other and side in ("left","right") and abs(v-y) == 10:
                mid = x + (-clearance(net) if side=="left" else 20)
                emit(g,net,[x,y,mid,y,mid,v,u,v], [mid,y,180 if side=="left" else 0])
            else:
                continue
            used.update((i,j))
            break

    for i,(g,net,x,y,side,key) in enumerate(ends):
        if i in used:
            continue
        dx,dy,angle = {"left":(-1,0,180), "right":(1,0,0),
                       "top":(0,1,90), "bottom":(0,-1,270)}[side]
        flag = page["rails"].get(net)
        up = 1 if flag=="Power" else -1
        if flag and dy == up:
            emit(g,net,[x,y,x,y+15*up],flag=flag)
        elif flag and dx and not any(e[5]==key and e[4]==side and 0 < (e[3]-y)*up <= 25 for e in ends):
            emit(g,net,[x,y,x+20*dx,y,x+20*dx,y+15*up],flag=flag)
        else:
            span = max(15,clearance(net)) if dx < 0 or dy < 0 else 15
            left,top,width,height = page["frames"][g]["box"]
            if dy < 0 and y-span <= top-height+5:
                # Keep long bottom labels clear of the frame and title block.
                far = x + (15 if x >= parts[key]["at"][0] else -span)
                emit(g,net,[x,y,x,y-15,far,y-15],[far,y-15,0])
                continue
            end = [x+span*dx,y+span*dy]
            emit(g,net,[x,y,*end], [*end,angle])
    return result
