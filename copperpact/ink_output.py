"""Cross-check requested footprint changes against individual GTO drawing commands."""
from collections import defaultdict
from math import dist, radians, tan

from .board_silk import _core_distance, _read_layers
from .sheet import ensure


class ViaInkConflict(ValueError):
    """A different route can move a via away from a fixed marking."""


def check_layout(board, plan):
    """Keep projected drill disks and neighbouring openings clear before import."""
    from .footprint_ink import _gap, _grow, _read
    from .footprint_patch import _turn
    parts = {p["ref"]: p for p in board["parts"]}
    width, height = board["board"][2:]
    mask = plan["settings"]["mask"]
    for ref, (l, b, r, t) in plan["boxes"].items():
        ensure(min(l, b, width-r, height-t) >= 1, "封装丝印可能越过板边 " + ref)
    for change in plan["changes"]:
        ink = _read(change["kind"], change["after"])
        for ref in change["refs"]:
            part = parts[ref]
            x, y = part["at"]
            inverse = (-part["rotation"]) % 360
            for _, u, v, _, drill in board["vias"]:
                point = _turn(u-x, v-y, inverse)
                if not ink.clears([[*point, *point]], drill/2+1):
                    raise ViaInkConflict("封装丝印可能触及过孔钻边 " + ref)
            for pad in board["pads"]:
                if pad["ref"] == ref:
                    continue
                u, v = _turn(pad["at"][0]-x, pad["at"][1]-y, inverse)
                w, h = pad["size"][::-1] if inverse % 180 else pad["size"]
                opening = _grow((u-w/2, v-h/2, u+w/2, v+h/2), mask)
                if _gap(ink.bounds, opening) < plan["settings"]["gap"]:
                    ensure(ink.clears([opening], plan["settings"]["gap"]),
                           "封装丝印过近相邻开窗 " + ref)


def _edges(part, path):
    def position(x, y):
        for _ in range(part["rotation"]//90):
            x, y = -y, x
        return (part["at"][0]+25.4*x, part["at"][1]+25.4*y)

    start = position(*path[:2])
    i = 2
    mode = None
    while i < len(path):
        if isinstance(path[i], str):
            mode = path[i]
            i += 1
        ensure(mode in ("L", "ARC"), "丝印路径类型不支持")
        angle = 0
        if mode == "ARC":
            angle = path[i]
            i += 1
            ensure(0 < abs(angle) < 360, "丝印弧角无效")
        end = position(path[i], path[i+1])
        i += 2
        # The signed sagitta selects both the side and the long/short sweep.
        s = tan(radians(angle)/4)
        x, y = start
        u, v = end
        middle = ((x+u+s*(v-y))/2, (y+v-s*(u-x))/2)
        yield start, end, middle, bool(angle)
        start = end


def check_changes(board, data, plan):
    """Match complete strokes and filled boundaries, not only the smallest clearance."""
    strokes = defaultdict(list)
    for a, b, r, line in _read_layers(data)["GTO"].segments:
        strokes[line].append((a, b, r))

    parts = {p["ref"]: p for p in board["parts"]}
    links = {p["ref"]: p["footprint"] for p in plan["bindings"]}
    ensure(links.keys() == parts.keys() and len(links) == len(plan["bindings"]), "丝印器件身份不符")
    count = 0
    for change in plan["changes"]:
        after = change["after"]
        fill = change["kind"] == "FILL"
        path = after["path"]
        if fill:
            path, = path
        ensure(change["refs"] and change["refs"] == sorted(
            ref for ref, uid in links.items() if uid == change["footprint"]), "丝印模板实例不符")
        for ref in change["refs"]:
            for start, end, middle, arc in _edges(parts[ref], path):
                for line, spans in strokes.items():
                    a, b = spans[0][0], spans[-1][1]
                    # A stroked arc may be plotted in reverse. The signed
                    # midpoint below still distinguishes complementary arcs.
                    forward = dist(start, a) <= .05 and dist(end, b) <= .05
                    reverse = arc and not fill and dist(start, b) <= .05 and dist(end, a) <= .05
                    if not (forward or reverse) or arc != (len(spans) > 1):
                        continue
                    # A fill has no stroke radius. The parser adds at most .04 µm
                    # for the chord and rounding guard on an arc.
                    radius = 0 if fill else after["width"]*12.7
                    if not -.025 <= spans[0][2]-radius <= (.065 if arc else .025):
                        continue
                    if min(_core_distance(u, v, middle, 0, 0) for u, v, _ in spans) <= .1:
                        break
                else:
                    raise ValueError(f"原生 GTO 未找到批准的图形 {ref} · {change['id']}")
                del strokes[line]
                count += 1
    # Match the approved board-level lettering separately. No GTO command
    # consumed for a footprint or earlier letter may stand for another stroke.
    for mark in plan.get("marks", []):
        for width, x, y, u, v in mark["lines"]:
            for line, spans in strokes.items():
                if len(spans) != 1:
                    continue
                a, b, radius = spans[0]
                if abs(2*radius-width) <= .05 and min(
                    max(dist(a, (x,y)), dist(b, (u,v))),
                    max(dist(b, (x,y)), dist(a, (u,v)))) <= .05:
                    break
            else:
                raise ValueError(f"原生 GTO 未找到引脚标识 {mark['ref']}.{mark['pin']}")
            del strokes[line]
            count += 1
    return count
