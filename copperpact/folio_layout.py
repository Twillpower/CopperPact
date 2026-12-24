"""Plan a native sheet from the actual footprint of each symbol and its leads."""
from math import ceil, isfinite
import re
from .folio import unit_geometry
from .lettering import advance


def _check(test, reason):
    if not test:
        raise ValueError(reason)


def _grid(n):
    return int(ceil(n / 5)) * 5


def _width(text):
    return sum(5 if ord(c) < 128 else 10 for c in text)


def _point(n):
    _check(type(n) in (float, int) and -10000 <= n <= 10000 and isfinite(n), "符号坐标无效")
    return n


def _cell(job, unit):
    ref = unit.split(".")[0]
    part = job["parts"][ref]
    native, geo = unit_geometry(job, unit)
    code = part["code"]
    bound = job["library"][code]
    box = geo.get("bodyBBox")
    _check(isinstance(box, dict), "缺少符号本体外廓 " + unit)
    left, bottom, right, top = [_point(box.get(k)) for k in ("minX", "minY", "maxX", "maxY")]
    _check(left < right and bottom < top, "本体外廓无效 " + unit)
    pts, pins, sides = set(), [], {}
    for p in geo["pins"]:
        n, side = p["pinNumber"], p.get("side")
        x, y = _point(p.get("x")), _point(p.get("y"))
        _check((x,y) not in pts and side in ("left","right","top","bottom"), "端点重合或无朝向 " + unit)
        cx = (box["minX"]+box["maxX"])/2
        cy = (box["minY"]+box["maxY"])/2
        _check({"left":x<=cx,"right":x>=cx,"top":y>=cy,"bottom":y<=cy}[side],
               "引线方向穿越符号本体 " + unit)
        pts.add((x,y))
        net = part["pins"][n]
        length = max(25, _grid(advance(net)+3)) if net else 5
        dx, dy = {"left":(-1,0),"right":(1,0),"top":(0,1),"bottom":(0,-1)}[side]
        if net:
            _check(x%5==0 and y%5==0, "连接引脚偏离栅格 " + unit + "." + n)
            track = y if dx else x
            _check(all(abs(v-track) >= 9 for v in sides.setdefault(side, [])), "同侧网标间距不足 " + unit)
            sides[side].append(track)
        end_x, end_y = x + dx*length, y + dy*length
        left, right = min(left, end_x), max(right, end_x)
        bottom, top = min(bottom, end_y), max(top, end_y)
        pins.append(dict(number=n, name=p.get("pinName"), x=x, y=y, net=net,
                         end=[end_x,end_y], angle=0 if dx else 90))
    # Some libraries return only the pin envelope for a bottom-entry symbol.
    # Keep the value above its inward pin ends, with room for a body there.
    if pins and all(p["side"] == "bottom" for p in geo["pins"]):
        inner = max(p["y"] + _point(p.get("length", 0)) for p in geo["pins"])
        if inner >= top:
            top = inner + max(20, box["maxY"] - box["minY"])
    width = max(_width(bound["name"]), _width(unit), 36)
    # Reserve a separate strip for rendered designator and dynamic value.
    anchor = _grid(max(left, min(box["minX"], right-width)))
    right = max(right, anchor+width)
    # The body box can use screen Y while the native symbol uses Y up.
    # Keep pin tips as measured. The value sits 12 below the designator,
    # with 4 units above either body top. Use spare headroom before reflow.
    caption_y = max(_grid(top)+19, _grid(-box["minY"])+12+4)
    ceiling = max(_grid(top)+35, caption_y+9)
    return dict(unit=unit, ref=ref, code=code, native=native, pins=pins,
                bounds=[-_grid(-left),-_grid(-bottom),_grid(right),ceiling],
                anchor=[anchor, caption_y])


def _place(cell, x, y):
    x, y = round(x/5)*5, round(y/5)*5
    a,b = cell["anchor"]
    placed = dict(cell, at=[x,y], anchor=[x+a,y+b], pins=[])
    for p in cell["pins"]:
        px,py = p["x"]+x, p["y"]+y
        u,v = p["end"][0]+x, p["end"][1]+y
        placed["pins"].append(dict(number=p["number"], name=p["name"], at=[px,py], net=p["net"],
                                  line=[px,py,u,v] if p["net"] else None,
                                  label=[min(px,u),min(py,v),p["angle"]] if p["net"] else None))
    return placed


def _banks(cells):
    """Return shared rails of aligned two-terminal symbols, independent of part type."""
    if len(cells)<3 or any(len(c["pins"])!=2 for c in cells):
        return []
    pairs = [sorted(c["pins"],key=lambda p:p["x"]) for c in cells]
    for left,right in pairs:
        if not (left["y"]==right["y"]==0 and left["end"][0]<left["x"]<right["x"]<right["end"][0]
                and left["net"] and right["net"] and left["net"]!=right["net"]):
            return []
    return [i for i in (0,1) if len({(pair[i]["net"],pair[i]["end"][0]) for pair in pairs})==1]


def _clear_rails(cells, library):
    """Keep vertical trunks clear of the captions above the branch pins."""
    shared = _banks(cells)
    if not shared:
        return
    pairs = [sorted(c["pins"], key=lambda p: p["x"]) for c in cells]
    for side in shared:
        # A vertical segment runs above every branch except the first.
        # Extend all leads together, before measuring the group's width.
        direction = 1 if side else -1
        edge = direction * pairs[0][side]["end"][0]
        for cell in cells[1:]:
            x = cell["anchor"][0]
            labels = (cell["unit"], library[cell["code"]]["name"])
            width = max(36, *(max(advance(s), _width(s)) for s in labels))
            edge = max(edge, _grid((x + width if side else -x) + 10))
        for cell, pair in zip(cells, pairs):
            pair[side]["end"][0] = direction * edge
            old = cell["bounds"][2*side]
            cell["bounds"][2*side] = direction * max(edge, direction * old)


def _rails(local, shared):
    result = []
    for side in shared:
        bank = [sorted(c["pins"],key=lambda p:p["at"][0])[side] for c in local]
        top = bank[0]["line"][2:]
        for pin in bank[1:]:
            end = pin["line"][2:]
            _check(top[0]==end[0] and top[1]>end[1], "并行支路未对齐")
            result.append([pin["net"],[*top,*end],None])
            pin["label"] = None
            top = end
    return result


def _pack(cells, width):
    """Choose line breaks that minimise row height without permuting the input."""
    n = len(cells)
    if _banks(cells):
        bounds = [c["bounds"] for c in cells]
        span = max(b[2] for b in bounds)-min(b[0] for b in bounds)
        if span > width:
            return None
        heights = [t-b for l,b,r,t in bounds]
        return (sum(heights)+15*n,0,[(i,i+1,span,h) for i,h in enumerate(heights)])
    costs = {n:(0,0,[])}
    for start in range(n-1,-1,-1):
        used, height = 0, 0
        for stop in range(start,n):
            x,y,r,t = cells[stop]["bounds"]
            used += r-x + (20 if stop > start else 0)
            if used > width:
                break
            height = max(height, t-y)
            if stop+1 in costs:
                h, slack, lines = costs[stop+1]
                score = (height+h+15, (width-used)**2+slack)
                if start not in costs or score < costs[start][:2]:
                    costs[start] = (*score, [(start,stop+1,used,height),*lines])
    return costs.get(0)


def _shapes(title, cells):
    """Measure a group's actual alternatives, keeping only useful line breaks."""
    caption = _grid(advance("00   " + title) * 1.4) + 30
    widths = {1120}
    # A new break can only occur when another complete row fits.
    if not _banks(cells):
        for start in range(len(cells)):
            used = 30
            for c in cells[start:]:
                used += c["bounds"][2] - c["bounds"][0]
                if used > 1120:
                    break
                widths.add(used)
                used += 20
    choices = []
    for width in sorted(widths):
        packed = _pack(cells, width-30)
        if not packed:
            continue
        used, _, lines = packed
        w = max(caption, max(row[2] for row in lines)+30)
        h = used + 35
        if w <= 1120 and (not choices or h < choices[-1][0]):
            choices.append((h, w, lines))
    _check(choices, "图面不足，请拆分功能组或缩短标题 " + title)
    return choices


def _blocks(groups):
    """Choose row breaks by height, then occupied area, without stretching frames."""
    shapes = [_shapes(title, items) for title, items in groups]
    n = len(groups)
    best = {n:(0,0,[])}
    for first in range(n-1,-1,-1):
        narrow = 0
        heights = set()
        for last in range(first,n):
            narrow += shapes[last][0][1] + (10 if last > first else 0)
            if narrow > 1120:
                break
            heights.update(h for h,_,_ in shapes[last])
            for limit in sorted(heights):
                row = []
                width = 0
                for i in range(first,last+1):
                    option = next((p for p in shapes[i] if p[0] <= limit), None)
                    if not option:
                        break
                    width += option[1] + (10 if row else 0)
                    if width > 1120:
                        break
                    row.append((groups[i], option))
                else:
                    height, cost, tail = best[last+1]
                    height += limit + (10 if tail else 0)
                    # Penalise wasted frame area and very uneven row lengths.
                    cost += sum(h*w for _,(h,w,_) in row) + (1120-width)**2//8
                    if first not in best or (height,cost) < best[first][:2]:
                        best[first] = height, cost, [(limit,width,row),*tail]
    return best[0]


def _route(cells):
    """Merge facing leads on the same row when a clear direct segment exists."""
    rows = {}
    for cell in cells:
        rows.setdefault(cell["at"][1],[]).append(cell)
    for row in rows.values():
        for prev, nxt in zip(row,row[1:]):
            if prev["at"][0] >= nxt["at"][0]:
                continue
            for pin in prev["pins"]:
                line = pin["line"]
                if not line or line[2] <= line[0]:
                    continue
                for other in nxt["pins"]:
                    end = other["line"]
                    if (end and end[2]<end[0] and line[1]==end[1] and line[2] < end[2]
                            and other["net"]==pin["net"] and end[0]-line[0] <= 150):
                        line[2] = end[0]
                        pin["label"][0] = _grid((line[0]+end[0]-advance(pin["net"]))/2)
                        other["line"] = other["label"] = None
                        break


def _index_lines(index, order):
    """Wrap only between entries, preserving complete destinations."""
    lines = []
    for net, dest in sorted(index.items()):
        if order not in dest:
            continue
        item = net + "  " + "/".join(f"{n:02d}" for n in dest if n != order)
        if lines and _width(lines[-1] + "     " + item) <= 1080:
            lines[-1] += "     " + item
        else:
            line = "跨页    " + item
            _check(_width(line) <= 1080, "单条跨页索引太长，请缩短网名或减少目标图页")
            lines.append(line)
    return lines


def _page(job, page, order, index):
    name = page["name"]
    _check(re.fullmatch(r"[\w +()-]{1,48}", name) is not None, "图页名称应由文字、数字与安全分隔符组成")
    notes = page.get("notes",[])
    _check(len(notes) <= 3 and all(_width(s) <= 900 for s in notes), "页下注释过长")
    groups = [(g["title"],[_cell(job,u) for u in g["units"]]) for g in page["groups"]]
    for _, items in groups:
        _clear_rails(items, job["library"])
    cells, frames, texts, rails = [], [], [], []
    count = len(job["pages"])
    _check(len(groups)<=40 and sum(len(g) for _,g in groups)<=120, "单页内容过多，需拆页")
    title = name if re.match(rf"0*{order}\s",name) else f"{order:02d}   {name}"
    single = len(groups)==1 and len(groups[0][1])==1
    floor = 60+16*len(notes)
    large = False
    if single:
        cell = groups[0][1][0]
        l,b,r,t = cell["bounds"]
        large = r-l>1140 or t-b>775-floor
    width, header = (1650,1120) if large else (1170,790)
    texts.extend([[35,header,title,16,"#134661"],
                  [width-220,header,f"工程评审  /  禁止上电     {order:02d} / {count:02d}",11,"#913722"]])
    for i, note in enumerate(notes):
        texts.append([35, 38 + 16*(len(notes)-i-1),note,10,"#455963"])
    if single:
        _check(r-l<=width-30 and t-b<=header-15-floor, "完整符号和引线超过可用图面，请使用带实际分部的库符号或更大图纸")
        cells.append(_place(cell,(width-l-r)/2, (header-15+floor-b-t)/2))
        # Long native pin numbers can protrude past the right terminal.
        for pin in cells[0]["pins"]:
            line = pin["line"]
            if line and line[2]>line[0] and len(pin["number"])>=3:
                pin["label"][0] += 5
        destinations = sorted({i for dest in index.values() if order in dest for i in dest if i!=order})
        if destinations:
            target = "跨页    " + "   ".join(f"{n:02d}" for n in destinations)
            _check(_width(target)<=450 and _width(title)*1.6<450, "页间索引或页标题过长")
            texts.append([width//2-90,header,target,10,"#235E77"])
            if large:
                routes = [f"{n:02d}    " + "   ".join(k for k,v in sorted(index.items())
                                                     if n in v and order in v) for n in destinations]
                if (max(map(_width,routes))<=685 and
                        floor+20*ceil(len(routes)/2)<cells[0]["at"][1]+b-10):
                    for j,route in enumerate(routes):
                        texts.append([40+800*(j%2),floor+20*((len(routes)-1)//2-j//2),route,11,"#235E77"])
    else:
        height,_,rows = _blocks(groups)
        entries = _index_lines(index, order)
        ceiling = 735 - max(0, len(entries)-1)*16
        _check(height<=ceiling-floor, name+" 的分组超过页面高度，请拆页")
        y = ceiling - (ceiling-floor-height)//2
        seq = 0
        for row_height, width_used, row in rows:
            x = 35 + (1120-width_used)//10*5
            for (title,items), (h,w,lines) in row:
                seq += 1
                frames.append([x,y,w,h])
                texts.append([x+12,y-19,f"{seq:02d}   {title}",12,"#175745"])
                local = []
                shared = _banks(items)
                top = y-35
                for start,end,occupied,rh in lines:
                    pos = x+(w-occupied)/2
                    for c in items[start:end]:
                        l,b,r,t = c["bounds"]
                        x0 = pos-min(v["bounds"][0] for v in items) if shared else pos-l
                        local.append(_place(c,x0,top-(rh+t+b)/2))
                        pos += r-l+20
                    top -= rh+15
                _route(local)
                rails.extend(_rails(local,shared))
                cells.extend(local)
                x += w+10
            y -= row_height+10
        for n, line in enumerate(entries):
            texts.append([35,754-16*n,line,10,"#235E77"])
    for cell in cells:
        l,b,r,t = cell["bounds"]
        x,y = cell["at"]
        _check(10<=x+l and x+r<=width-12 and y+b>=floor-3 and y+t<=header-12, "图元占用图框 " + cell["unit"])
    return dict(name=name, units=cells, frames=frames, texts=texts,
                **({"rails":rails} if rails else {}), **({"paper":"A3"} if large else {}))


def layout(job):
    """Resolve named device units and reserve non-overlapping label corridors."""
    pages = job["pages"]
    _check(1<=len(pages)<=64, "需要 1–64 个图页")
    index = {name:[] for name in job["links"]}
    for i,page in enumerate(pages,1):
        nets = set()
        for g in page["groups"]:
            for key in g["units"]:
                ref,_,suffix = key.partition(".")
                part = job["parts"][ref]
                pins = part["units"][suffix] if suffix else part["pins"]
                nets.update(part["pins"][n] for n in pins)
        for net in index.keys() & nets:
            index[net].append(i)
    return [_page(job,page,i,index) for i,page in enumerate(pages,1)]
