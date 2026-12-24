"""Read the outer ink height of complete designator groups, without inferring glyphs."""

from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .board_silk import _check, _parse


def _artwork(data):
    _check(type(data) is bytes and 0 < len(data) <= 5500000, "位号光绘压缩包无效")
    try:
        with ZipFile(BytesIO(data)) as z:
            names = z.namelist()
            _check(len(names) <= 64 and len(set(n.upper() for n in names)) == len(names)
                   and sum(i.file_size for i in z.infolist()) <= 64000000, "位号光绘清单异常")
            files = [n for n in names if n.upper().endswith(".GTO")]
            _check(files == ["Gerber_TopSilkscreenLayer.GTO"]
                   and z.getinfo(files[0]).file_size <= 5500000, "原生顶丝印缺失或不唯一")
            return z.read(files[0])
    except (BadZipFile, RuntimeError, OSError, EOFError, ZlibError) as exc:
        raise ValueError("位号光绘无法读取") from exc


def _strokes(raw):
    drawing = _parse(raw, "GTO")
    # Keep the same line numbering as board_silk, including CRLF exports.
    rows = raw.decode("ascii").replace("\r\n", "\n").strip("\n").split("\n")
    start, end = "G04 Text Start*", "G04 Text End*"
    _check(rows.count(start) == rows.count(end) == 1, "原生位号文字区缺失或重复")
    first, last = rows.index(start)+1, rows.index(end)+1
    _check(first < last, "原生位号文字区顺序不符")
    expected = set()
    moved = pending = False
    for i in range(first+1, last):
        row = rows[i-1]
        if not row:
            continue
        if re.fullmatch(r"G54D\d+\*", row):
            moved = False
            continue
        _check(re.fullmatch(r"G01X-?\d+Y-?\d+D0[12]\*", row), f"不支持第 {i} 行位号绘法")
        if row.endswith("D02*"):
            moved = pending = True
        else:
            _check(moved, "位号笔画跨越文字区")
            pending = False
            expected.add(i)
    strokes = [s for s in drawing.segments if first < s[3] < last]
    _check(expected and not pending and len(strokes) == len(expected)
           and {s[3] for s in strokes} == expected, "位号文字区笔画不完整")
    return strokes


def dimensions(ref, font):
    """Envelope in µm for the host's left-bottom anchor and 7 mil stroke."""
    return 26*font*len(ref)+180, 26*font+208


def _boxes(points):
    _check(type(points) is list and points, "需要位号排位表")
    ids, boxes = set(), {}
    for row in points:
        _check(isinstance(row, (list, tuple)) and len(row) == 9, "位号排位格式无效")
        uid, ref, _, _, sx, sy, font, width, rotation = row
        _check(type(uid) is str and uid.strip() and uid not in ids and type(ref) is str
               and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,31}", ref) and ref not in boxes,
               "位号或器件标识无效")
        _check(all(type(n) is int for n in row[2:]) and 42 <= font <= 100 and width == 7
               and rotation in (0, 90, 180, 270), "位号排位参数无效")
        ids.add(uid)
        span, rise = dimensions(ref, font)
        boxes[ref] = (sx*100, sy*100, (sx+span)*100, (sy+rise)*100, width*2540)
    return boxes


def measure(data, points, minimum):
    """Measure each horizontal top label in µm. A zero threshold only reports heights."""
    _check(type(minimum) is int and minimum >= 0, "要求的位号高度须为非负整数微米")
    boxes = _boxes(points)
    strokes = _strokes(_artwork(data))
    _check(len(strokes)*len(boxes) <= 1000000, "位号测量规模超限")
    bounds = {}
    for a, b, radius, line in strokes:
        # Straight circular strokes use exact 4.5 endpoints and diameters.
        # Recover 0.01 µm ticks before computing either edge or comparing limits.
        x, y, u, v = (round(n*100) for n in (*a, *b))
        diameter = round(radius*200)
        _check(a != b and diameter > 0, f"位号第 {line} 行笔画退化")
        r = diameter//2
        low, high = min(y, v)-r, max(y, v)+r
        owners = [ref for ref, (l, bottom, right, top, width) in boxes.items()
                  if l <= min(x, u)-r and max(x, u)+r <= right and bottom <= low and high <= top]
        _check(len(owners) == 1, f"位号第 {line} 行笔画无法唯一归属")
        ref = owners[0]
        _check(diameter == boxes[ref][4], f"{ref} 位号实绘笔宽不符")
        lo, hi = bounds.get(ref, (low, high))
        bounds[ref] = min(lo, low), max(hi, high)
    _check(bounds.keys() == boxes.keys(), "原生光绘缺失位号笔画")
    heights = {}
    for ref, (lo, hi) in bounds.items():
        _check(hi-lo >= minimum*100, f"{ref} 位号实绘高度 {(hi-lo)/100} µm 低于 {minimum} µm")
        heights[ref] = (hi-lo)/100
    return heights
