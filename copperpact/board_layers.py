"""Read-only geometry comparison for metric 4.5, two-layer LCEDA Gerber exports."""

from collections import Counter, defaultdict
from decimal import Decimal
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile


_NAMES = {"GTL": "TopLayer", "GBL": "BottomLayer", "GTP": "TopPasteMaskLayer",
          "GTS": "TopSolderMaskLayer", "GBS": "BottomSolderMaskLayer"}


def _check(value, message):
    if not value:
        raise ValueError(message)


def _round_macro():
    """Describe the permitted AM construction. Never evaluate macro expressions."""
    corners = ["$2,$3", "$4,$5", "0-$2,0-$3", "0-$4,0-$5"]
    # Four equal corner circles joined by four strokes and one filled rectangle.
    edges = corners + corners[:1]
    circles = ["1,1,$1," + p for p in corners]
    strokes = ["20,1,$1," + a + "," + b + ",0" for a, b in zip(edges, edges[1:])]
    fill = "4,1,4," + ",".join(edges) + ",0"
    return "%AMRoundRect*" + "*".join([*circles, *strokes, fill]) + "*%"


def _aperture(shape, numbers, macro):
    # Keep decimal micrometres for comparing mask expansions below a whole unit.
    _check(re.fullmatch(r"-?\d{1,4}(?:\.\d{1,5})?(?:X-?\d{1,4}(?:\.\d{1,5})?){0,4}",
                        numbers), "光圈尺寸格式无效")
    values = [Decimal(x)*1000 for x in numbers.split("X")]
    if shape == "RoundRect":
        _check(macro and len(values) == 5, "缺少圆角矩形宏或参数")
        d, x, y, u, v = values
        # A, B, -A, -B must be four distinct corners. Either axis may lead.
        adjacent = (x == u and y == -v) or (x == -u and y == v)
        _check(d > 0 and x != 0 and y != 0 and adjacent, "圆角矩形方向或尺寸无效")
        return "rect", 2*abs(x)+d, 2*abs(y)+d, d/2
    _check(min(values) > 0 and len(values) == (1 if shape == "C" else 2), "光圈外廓错误")
    _check(shape != "O" or values[0] != values[1], "长圆光圈长短轴相等")
    return ({"C": "circle", "R": "rect", "O": "oval"}[shape], values[0], values[-1], Decimal(0))


def _mask_rectangle(records):
    """Read one dark, straight, single-contour G36 region, up to and including G37."""
    # A region has no stroke radius. Check the raw ticks before deriving the
    # centre, which can lie halfway between two 4.5 coordinates.
    vertices = []
    for action in "21111":
        _, row = next(records, (None, ""))
        m = re.fullmatch(r"G01X(-?\d{1,9})Y(-?\d{1,9})D0([12])\*", row)
        _check(m and m[3] == action, "阻焊区域须为单次定位和四条直线")
        vertices.append((int(m[1]), int(m[2])))
    _check(next(records, (None, ""))[1] == "G37*" and vertices[0] == vertices[-1],
           "阻焊区域未闭合或存在其他轮廓")
    xs, ys = (sorted(set(axis)) for axis in zip(*vertices))
    _check(len(xs) == len(ys) == 2 and len(set(vertices)) == 4 and
           all((x == u) != (y == v) for (x, y), (u, v) in zip(vertices, vertices[1:])),
           "阻焊区域不是正交矩形")
    center = tuple(Decimal(sum(axis))/200 for axis in (xs, ys))
    w, h = (Decimal(b-a)/100 for a, b in (xs, ys))
    return center, ("rect", w, h, Decimal(0))


def _parse(raw, layer, *, precise=False):
    rows = raw.decode("ascii").strip().splitlines()
    _check(rows and rows[0] == "G04 Layer: " + _NAMES[layer] + "*" and rows[-1] == "M02*",
           "层标识或结束符错误")
    tools, flashes, tracks = {}, {}, Counter()
    header = ["%FSLAX45Y45*%", "%MOMM*%"]
    active = point = None
    macro = drawing = pending = False
    records = enumerate(rows[1:-1], 2)
    for _, row in records:
        if not row or re.fullmatch(r"G04 (?!Layer:)[^*]*\*", row):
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
                _check(m and m[1] not in tools, "光圈定义不支持或重复")
                tools[m[1]] = _aperture(m[2], m[3], macro)
            continue
        if row == "G36*":
            _check(layer in ("GTS", "GBS") and not pending, "仅阻焊层可使用独立矩形区域")
            pos, tool = _mask_rectangle(records)
            if not precise:
                pos = tuple(map(round, pos))
            _check(pos not in flashes, "重复阻焊窗")
            flashes[pos] = tool
            point = None
            continue
        m = re.fullmatch(r"G54D(\d+)\*", row)
        if m:
            _check(m[1] in tools and not pending, "光圈选择错误")
            active = tools[m[1]]
            point = None
            continue
        m = re.fullmatch(r"G01X(-?\d{1,9})Y(-?\d{1,9})D0([123])\*", row)
        _check(m and active, "未支持的光绘指令")
        pos = tuple(Decimal(v)/100 for v in (m[1], m[2]))
        if not precise:
            pos = tuple(map(round, pos))
        if m[3] == "3":
            _check(not pending and pos not in flashes, "重复闪孔或缺失画线")
            flashes[pos] = active
            point = None
        elif m[3] == "2":
            _check(not pending, "不完整的直线")
            point, pending = pos, True
        else:
            _check(active[0] == "circle" and point and point != pos, "直线缺少起点或线宽错误")
            tracks[active[1] if precise else round(active[1]), *sorted((point, pos))] += 1
            point, pending = pos, False
    _check(drawing and not pending, "未完成光绘数据")
    return flashes, tracks


def _span(a, b):
    """Project a nonempty grid segment onto its supporting line."""
    (x, y), (u, v) = sorted((a, b))
    _check((x, y) != (u, v), "铜线长度不足")
    if x == u:
        return ("v", x), y, v
    _check(y == v or abs(y-v) == u-x, "铜线方向不符")
    slope = (v-y)//(u-x)
    return (slope, y-slope*x), x, u


def _track_nets(board, side, tracks):
    """Attribute every original stroke once, using the checked board as the net authority."""
    planned, actual = defaultdict(list), defaultdict(list)
    for net, layer, width, x, y, u, v in board["lines"]:
        _check(type(layer) is int and layer in (1, 2), "铜线层无效")
        if layer == side:
            _check(type(net) is str and net.strip() and
                   all(type(n) is int for n in (width, x, y, u, v)) and width > 0,
                   "铜线网络、坐标或线宽无效")
            line, lo, hi = _span((x, y), (u, v))
            planned[line].append((lo, hi, width, net))
    for stroke, count in tracks.items():
        _check(count == 1, "光绘铜线重复")
        _, a, b = stroke
        line, lo, hi = _span(tuple(map(round, a)), tuple(map(round, b)))
        actual[line].append((lo, hi, stroke))
    _check(actual.keys() == planned.keys(), f"第 {side} 层走线缺失、多出或偏移")
    owners = {}
    for line, spans in planned.items():
        # Network and width boundaries are hard stops, even along a continuous line.
        runs = []
        for lo, hi, width, net in sorted(spans):
            _check(not runs or lo >= runs[-1][1], "板图铜线重复覆盖或归属冲突")
            if runs and lo == runs[-1][1]:
                _check(runs[-1][3] == net, "相接铜线网络归属冲突")
                if runs[-1][2] == width:
                    runs[-1][1] = hi
                    continue
            runs.append([lo, hi, width, net])

        pieces = iter(sorted(actual[line]))
        for cursor, end, width, net in runs:
            previous = None
            while cursor < end:
                piece = next(pieces, None)
                _check(piece and piece[0] == cursor and piece[1] <= end,
                       f"第 {side} 层 {net} 走线缺失、重叠或越界")
                _, cursor, stroke = piece
                size, a, b = stroke
                _check(round(size) == width, f"第 {side} 层 {net} 走线宽度不符")
                if previous:
                    # The internal join has two measured ends. Do not round away
                    # a gap, overlap, bend or change of aperture at this point.
                    old, (x, y), joint = previous
                    _check(old == size and joint == a and
                           (a[0]-x)*(b[1]-y) == (a[1]-y)*(b[0]-x),
                           f"第 {side} 层 {net} 分段铜线不连续、不共线或变宽")
                owners[stroke] = net
                previous = stroke
        _check(next(pieces, None) is None, f"第 {side} 层走线多出或重叠")
    return owners


def _compare(board, layer, raw, differences):
    positions, tracks = _parse(raw, layer, precise=True)
    flashes = {tuple(map(round, point)): tool for point, tool in positions.items()}
    _check(len(flashes) == len(positions), "重复闪孔")
    side = 2 if layer.startswith("GB") else 1
    copper = layer in ("GTL", "GBL")
    mask = layer in ("GTS", "GBS")
    expect = {}

    def add(pos, shape, width, height, owner):
        _check(tuple(pos) not in expect, "预期焊盘或孔位重复")
        expect[tuple(pos)] = shape, width, height, owner

    if copper:
        _track_nets(board, side, tracks)
        for _, x, y, diameter, _ in board["vias"]:
            add([x, y], "circle", diameter, diameter, None)
    else:
        _check(not tracks, f"{layer} 存在额外走线")
    for pad in board["pads"]:
        hole = pad["drill"] > 0
        if (side == 2 and not hole) or (layer == "GTP" and hole):
            continue
        shape = pad.get("shape", "circle" if hole else "rect")
        add(pad["at"], shape, *pad["size"], pad)
    _check(expect.keys() == flashes.keys(), f"{layer} 闪孔位置或数量不符")
    for center, (shape, width, height, pad) in expect.items():
        actual, w, h, r = flashes[center]
        _check(actual == shape, f"{layer} {center} 焊盘形状不符")
        if not mask:
            _check(not r and (round(w), round(h)) == (width, height),
                   f"{layer} {center} 焊盘尺寸不符")
            continue
        dx, dy = (w-width)/2, (h-height)/2
        expected = board["rules"]["mask"]
        if r or dx != expected or dy != expected:
            differences.append(dict(layer=layer, ref=pad["ref"], pin=pad["pin"], at_um=list(center),
                                    expected_um=expected, expansion_um=[float(dx), float(dy)],
                                    delta_um=[float(dx-expected), float(dy-expected)],
                                    radius_um=float(r)))
    return dict(flashes=len(flashes), tracks=tracks.total())


def verify_layers(board, raw_zip_bytes):
    """Check both copper faces, top paste and mask openings. Never authorize manufacture."""
    _check(board.get("unit") == "um" and type(raw_zip_bytes) is bytes and
           len(raw_zip_bytes) <= 5500000, "需要微米板级数据及有界的原生 ZIP")
    _check(all(p.get("side", "Top") == "Top" for p in board.get("parts", []))
           and all(p.get("side", "Top") == "Top" for p in board["pads"]),
           "原生光绘核对仅支持顶面装配")
    required = {"GTL", "GTS"}
    if any(not p["drill"] for p in board["pads"]):
        required.add("GTP")
    if any(p["drill"] for p in board["pads"]):
        required.update(("GBL", "GBS"))
    if board["vias"] or any(line[1] == 2 for line in board["lines"]):
        required.add("GBL")
    layers, differences = {}, []
    try:
        with ZipFile(BytesIO(raw_zip_bytes)) as z:
            names = z.namelist()
            _check(0 < len(names) <= 64 and len({n.upper() for n in names}) == len(names)
                   and sum(i.file_size for i in z.infolist()) <= 64000000, "压缩包清单异常")
            for name in names:
                ext = name.rsplit(".", 1)[-1].upper()
                _check(not any(ch in name for ch in "/\\:") and ext in (
                    *_NAMES, "GKO", "GTO", "GBO", "GDD", "GDL", "DRL", "JSON", "TXT"),
                    "存在未审核的附加层或路径")
                if ext in _NAMES:
                    _check(ext not in layers, "光绘层重复 " + ext)
                    layers[ext] = _compare(board, ext, z.read(name), differences)
            _check(required <= layers.keys(), "缺少原生光绘层 " + ", ".join(sorted(required-layers.keys())))
    except (BadZipFile, RuntimeError, OSError) as exc:
        raise ValueError("原生光绘文件无法读取") from exc
    return dict(status="review_required", release_allowed=False, copper_match=True, paste_match=True,
                mask_match=not differences, layers=layers, mask_differences=differences)
