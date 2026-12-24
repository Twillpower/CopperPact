"""Read-only measurements of positive, metric native Gerber silkscreen artwork."""

from dataclasses import dataclass, field
from io import BytesIO
from math import atan2, ceil, cos, dist, floor, hypot, sin, sqrt, tau
import re
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .board_layers import _aperture, _check, _mask_rectangle, _round_macro


_NAMES = {"GTO": "TopSilkscreenLayer", "GBO": "BottomSilkscreenLayer",
          "GTS": "TopSolderMaskLayer", "GBS": "BottomSolderMaskLayer", "GKO": "BoardOutlineLayer"}
_METRICS = ("min_width_um", "min_mask_gap_um", "min_edge_gap_um")
_XY = re.compile(r"G0([123])X(-?\d{1,9})Y(-?\d{1,9})(?:I(-?\d{1,9})J(-?\d{1,9}))?D0([123])\*")


@dataclass
class _Drawing:
    # Each segment includes its stroke radius plus any arc approximation error.
    segments: list = field(default_factory=list)
    windows: list = field(default_factory=list)
    fills: list = field(default_factory=list)
    widths: list = field(default_factory=list)
    arcs: int = 0
    flashes: int = 0
    duplicate_vertices: int = 0
    max_guard: float = 0.0


def _arc(a, b, i, j, ccw):
    cx, cy = a[0]+i, a[1]+j
    radius = hypot(i, j)
    mismatch = abs(radius-dist((cx, cy), b))
    _check(radius > mismatch and mismatch <= .03, "圆弧半径不一致")
    start = atan2(-j, -i)
    end = atan2(b[1]-cy, b[0]-cx)
    direction = 1 if ccw else -1
    sweep = ((end-start)*direction) % tau if a != b else tau
    # 1 - cos(angle/2) <= angle²/8. Cover endpoint rounding as well.
    n = max(4, ceil(sweep*sqrt(radius/.08)))
    _check(sweep and n <= 4096, "圆弧超出可测范围")
    step = direction*sweep/n
    vertices = [(cx+radius*cos(start+k*step), cy+radius*sin(start+k*step)) for k in range(1, n)]
    return [*vertices, b], radius*step**2/8+mismatch


def _simple(vertices):
    _check(len(vertices) >= 4 and vertices[0] == vertices[-1], "填充区未闭合或退化")

    def cross(a, b, p):
        return (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])

    # A single valid contour cannot backtrack or touch a non-neighbouring edge.
    edges = list(zip(vertices, vertices[1:]))
    for i, (a, b) in enumerate(edges):
        prev = edges[i-1][0]
        _check(cross(prev, a, b) or (a[0]-prev[0])*(b[0]-a[0]) +
               (a[1]-prev[1])*(b[1]-a[1]) > 0, "填充区折返")
        for c, d in edges[i+2:len(edges) if i else -1]:
            if any(max(a[k], b[k]) < min(c[k], d[k]) or
                   max(c[k], d[k]) < min(a[k], b[k]) for k in (0, 1)):
                continue
            _check(cross(a, b, c)*cross(a, b, d) > 0 or
                   cross(c, d, a)*cross(c, d, b) > 0, "填充区自交")


def _parse(raw, ext):
    _check(len(raw) <= 5500000 and raw.count(b"\n") <= 50000, "图层规模超出测量范围")
    rows = raw.decode("ascii").replace("\r\n", "\n").strip("\n").split("\n")
    _check(0 < len(rows) <= 50000 and rows[0] == "G04 Layer: "+_NAMES[ext]+"*" and
           rows[-1] == "M02*", "层标识、规模或结束符错误")
    silk = ext in ("GTO", "GBO")
    drawings = _Drawing()
    tools = {}
    header = ["%FSLAX45Y45*%", "%MOMM*%"]
    active = point = polygon = None
    macro = drawing = pending = False
    polygon_work = 0
    records = enumerate(rows[1:-1], 2)
    for line, row in records:
        if not row or re.fullmatch(r"G04 (?!Layer:)[^*\r]*\*", row):
            continue
        if header:
            _check(row == header.pop(0), "仅支持公制 4.5 绝对坐标")
            continue
        if not drawing:
            if row == "G75*":
                drawing = True
            elif not macro and row == _round_macro():
                macro = True
            else:
                m = re.fullmatch(r"%ADD([1-9]\d{1,4})(C|R|O|RoundRect),([^*]+)\*%", row)
                _check(m and m[1] not in tools, f"第 {line} 行光圈定义不支持或重复")
                shape, w, h, r = _aperture(m[2], m[3], macro)
                tools[m[1]] = shape, float(w), float(h), float(r)
            continue
        select = re.fullmatch(r"G54D(\d+)\*", row)
        if select:
            _check(select[1] in tools and not pending and polygon is None, "光圈选择错误")
            active, point = tools[select[1]], None
            continue
        if row == "G36*" and ext in ("GTS", "GBS"):
            _check(not pending and polygon is None, "阻焊区域起点无效")
            pos, (shape, w, h, corner) = _mask_rectangle(records)
            drawings.windows.append((tuple(map(float, pos)), shape, float(w), float(h), float(corner), line))
            point = None
            continue
        if row == "G36*":
            _check(silk and polygon is None and not pending, "不支持的区域起点")
            point, polygon, first = None, [], line
            continue
        if row == "G37*":
            _check(polygon and not pending, "填充区缺少边界")
            polygon_work += len(polygon)**2
            _check(polygon_work <= 2000000, "填充区过于复杂")
            _simple(polygon)
            drawings.fills.append((polygon, first))
            point = polygon = None
            continue

        m = _XY.fullmatch(row)
        _check(m and active, f"第 {line} 行光绘指令不支持或缺少光圈")
        interpolation, x, y, i, j, action = m.groups()
        curved = interpolation != "1"
        _check(curved == (i is not None) and (not curved or (silk and action == "1")),
               f"第 {line} 行插补模式不支持")
        pos = int(x)/100, int(y)/100
        shape, width, height, corner = active
        if action == "3":
            _check(not pending and polygon is None and ext != "GKO", "意外闪孔")
            if silk:
                _check(shape == "circle", "只支持圆形丝印闪孔")
                drawings.segments.append((pos, pos, width/2, line))
                drawings.flashes += 1
            else:
                drawings.windows.append((pos, shape, width, height, corner, line))
            point = None
        elif action == "2":
            _check((silk or ext == "GKO") and not pending and not polygon, "不支持的移动或多轮廓")
            point, pending = pos, True
            if polygon is not None:
                polygon.append(point)
        else:
            _check(point and (shape == "circle" or polygon is not None), "描线缺少起点或光圈错误")
            if pos == point and not curved and polygon is not None:
                drawings.duplicate_vertices += 1
                continue
            # Gerber §2.4: a zero-length linear draw paints its entire circular
            # aperture. Keep the point segment and width for all clearance checks.
            _check(silk or pos != point, "板框零长度描线")
            vertices, guard = [pos], 0
            if curved:
                vertices, guard = _arc(point, pos, int(i)/100, int(j)/100, interpolation == "3")
                drawings.arcs += 1
                drawings.max_guard = max(drawings.max_guard, guard)
            if polygon is None:
                drawings.widths.append(width)
                radius = width/2
            else:
                polygon.extend(vertices)
                radius = 0
            for vertex in vertices:
                drawings.segments.append((point, vertex, radius+guard, line))
                point = vertex
            pending = False
        _check(len(drawings.segments) <= 50000, "图元过多")
    _check(drawing and not pending and polygon is None, "未完成的光绘数据")
    return drawings


def _outline(drawing, board):
    edges = [(a, b) for a, b, _, _ in drawing.segments]
    _check(len(edges) == 4 and all(b == edges[(i+1) % 4][0] for i, (_, b) in enumerate(edges)),
           "板框须为闭合矩形")
    w = max(a[0] for a, _ in edges)
    h = max(a[1] for a, _ in edges)
    _check(w > 0 and h > 0 and {a for a, _ in edges} == {(0, 0), (0, h), (w, h), (w, 0)}
           and all(a[0] == b[0] or a[1] == b[1] for a, b in edges)
           and all(type(v) is int for v in board["board"])
           and [0, 0, round(w), round(h)] == board["board"], "原生板框与微米板不符")
    return w, h


def _openings(drawing, board, bottom):
    expected = {}
    for pad in board["pads"]:
        _check(type(pad["drill"]) is int and pad["drill"] >= 0 and
               all(isinstance(pad[k], str) and pad[k] for k in ("ref", "pin")), "焊盘信息无效")
        if bottom and not pad["drill"]:
            continue
        center = tuple(pad["at"])
        _check(len(center) == 2 and all(type(n) is int for n in center)
               and center not in expected, "预期阻焊窗重复或坐标异常")
        expected[center] = pad
    windows = []
    for pos, shape, w, h, radius, line in drawing.windows:
        pad = expected.pop(tuple(map(round, pos)), None)
        _check(pad and shape == pad.get("shape", "circle" if pad["drill"] else "rect"),
               f"阻焊第 {line} 行闪孔位置或形状不符")
        r = min(w,h)/2 if shape in ("circle","oval") else radius
        # A rounded opening is the Minkowski sum of an inner rectangle and a disk.
        windows.append((pos, w/2-r, h/2-r, r,
                        dict(ref=pad["ref"], pin=pad["pin"], mask_line=line, at_um=list(pos))))
    _check(not expected, "缺失阻焊窗")
    return windows


def _core_distance(a, b, center, hx, hy):
    """Segment to closed axis-aligned rectangular core, including point cores."""
    x, y = a[0]-center[0], a[1]-center[1]
    dx, dy = b[0]-a[0], b[1]-a[1]
    norm = dx*dx+dy*dy

    def corner(u, v):
        t = min(1, max(0, ((u-x)*dx+(v-y)*dy)/norm)) if norm else 0
        return hypot(x+t*dx-u, y+t*dy-v)

    if not hx and not hy:
        return corner(0, 0)
    # A crossing can have neither an endpoint nor a corner on the other object.
    low, high = 0, 1
    for p, d, half in ((x, dx, hx), (y, dy, hy)):
        if not d:
            if abs(p) > half:
                break
            continue
        left, right = sorted(((-half-p)/d, (half-p)/d))
        low, high = max(low, left), min(high, right)
    else:
        if low <= high:
            return 0
    return min(hypot(max(0, abs(x)-hx), max(0, abs(y)-hy)),
               hypot(max(0, abs(x+dx)-hx), max(0, abs(y+dy)-hy)),
               *(corner(u, v) for u in (-hx, hx) for v in (-hy, hy)))


def _inside(center, polygon):
    x, y = center
    inside = False
    for (u, v), (s, t) in zip(polygon, polygon[1:]):
        if (v > y) != (t > y) and x < u+(s-u)*(y-v)/(t-v):
            inside = not inside
    return inside


def _measure(ink, windows, w, h):
    _check(len(ink.segments)*len(windows) <= 1000000, "丝印和阻焊图元过多")
    edge_gap = mask_gap = None
    edge = mask = None
    for a, b, r, line in ink.segments:
        distance, side = min((min(a[0], b[0]), "left"), (w-max(a[0], b[0]), "right"),
                             (min(a[1], b[1]), "bottom"), (h-max(a[1], b[1]), "top"))
        if edge_gap is None or distance-r < edge_gap:
            edge_gap, edge = distance-r, dict(silk_line=line, edge=side)
        for pos, hx, hy, radius, owner in windows:
            gap = _core_distance(a, b, pos, hx, hy)-radius-r
            if mask_gap is None or gap < mask_gap:
                mask_gap, mask = gap, dict(silk_line=line, **owner)
    for polygon, line in ink.fills:
        for pos, _, _, _, owner in windows:
            if mask_gap > 0 and _inside(pos, polygon):
                mask_gap, mask = 0, dict(silk_line=line, enclosed=True, **owner)

    def lower(value):
        return None if value is None else floor(round(value, 8)*1000)/1000

    return dict(strokes=len(ink.widths), arcs=ink.arcs, regions=len(ink.fills), flashes=ink.flashes,
                duplicate_vertices=ink.duplicate_vertices, arc_guard_um=ceil(ink.max_guard*1000)/1000,
                mask_openings=len(windows), min_width_um=min(ink.widths, default=None),
                min_mask_gap_um=lower(mask_gap), min_edge_gap_um=lower(edge_gap),
                nearest_mask=mask, nearest_edge=edge)


def _read_layers(raw):
    _check(type(raw) is bytes and len(raw) <= 5500000, "原生 ZIP 类型或大小异常")
    layers = {}
    with ZipFile(BytesIO(raw)) as z:
        names = z.namelist()
        _check(0 < len(names) <= 64 and len({n.upper() for n in names}) == len(names)
               and sum(i.file_size for i in z.infolist()) <= 64000000, "压缩包清单异常")
        for name in names:
            ext = name.rsplit(".", 1)[-1].upper()
            _check("." in name and not any(ch in name for ch in "/\\:") and ext in (
                *_NAMES, "GTL", "GBL", "GTP", "GDD", "GDL", "DRL", "JSON", "TXT"),
                "附加层或路径未审核")
            if ext in _NAMES:
                _check(ext not in layers, "光绘层重复 "+ext)
                try:
                    layers[ext] = _parse(z.read(name), ext)
                except ValueError as exc:
                    raise ValueError(f"{ext} {exc}") from exc
        _check(layers.keys() == _NAMES.keys(), "缺少光绘层 "+", ".join(sorted(_NAMES.keys()-layers.keys())))
    return layers


def inspect_silk(board, raw_zip_bytes):
    """Measure ink against actual mask windows and edge. Never authorize release."""
    result = dict(unit="um", complete=False, status="blocked", release_allowed=False,
                  issues=[], layers={}, pending=["filled_feature_size", "legend_content",
                                                "text_legibility", "factory_limits"],
                  **dict.fromkeys(_METRICS))
    try:
        _check(isinstance(board, dict) and board.get("unit") == "um" and board.get("pads"),
               "需要非空微米板数据")
        layers = _read_layers(raw_zip_bytes)
        w, h = _outline(layers["GKO"], board)
        for ext, mask in (("GTO", "GTS"), ("GBO", "GBS")):
            windows = _openings(layers[mask], board, ext == "GBO")
            data = _measure(layers[ext], windows, w, h)
            result["layers"][ext] = data
            for key, label in (("min_edge_gap_um", "板边"), ("min_mask_gap_um", "阻焊窗")):
                if data[key] is not None and data[key] <= 0:
                    result["issues"].append(f"{ext} 丝印与{label}净距非正")
        for key in _METRICS:
            result[key] = min((d[key] for d in result["layers"].values() if d[key] is not None),
                              default=None)
        _check(result["min_edge_gap_um"] is not None, "两面均无丝印")
        result["complete"] = True
        if not result["issues"]:
            result["status"] = "review_required"
    except (BadZipFile, RuntimeError, OSError, EOFError, ZlibError) as exc:
        result["issues"].append("原生压缩包无法读取 "+type(exc).__name__)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        result["issues"].append(str(exc))
    return result
