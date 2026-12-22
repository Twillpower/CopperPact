"""Standalone review candidate for a positive, top-side Gerber legend."""

from math import dist, hypot
import re
from zipfile import BadZipFile
from zlib import error as ZlibError

from .board_layers import _check
from .board_silk import _measure, _openings, _outline, _parse, _read_layers


# Original single-stroke lettering on a 6 by 8 grid, read left to right.
# Each pair is an (x, y) point from the baseline. A space lifts the pen.
_FONT = {
    "A": "003860 1353", "B": "00085867655404 5463615000",
    "C": "6758180701105061", "D": "00084866624000",
    "E": "68080060 0454", "F": "000868 0454", "G": "67581807011050616434",
    "H": "0008 6068 0464", "I": "0868 3830 0060", "J": "0868 585140100102",
    "K": "0008 680360", "L": "080060", "M": "0008346860", "N": "00086068",
    "O": "185867615010010718", "P": "00085867655404", "Q": "185867624010010718 3360",
    "R": "00085867655404 3460", "S": "675818070514546361501001",
    "T": "0868 3830", "U": "080110506168", "V": "083068", "W": "0810345068",
    "X": "0860 0068", "Y": "083468 3430", "Z": "08680060",
    "0": "185867615010010718 0167", "1": "163830 1050", "2": "06185867650060",
    "3": "085867655424 5463615000", "4": "50580363", "5": "680805556461501001",
    "6": "675818070110506163541403", "7": "086820", "8": "185867655414050718 1403011050616354",
    "9": "112050616758180705145465",
}


def _gap(a, b):
    return hypot(max(0, a[0]-b[2], b[0]-a[2]), max(0, a[1]-b[3], b[1]-a[3]))


def _box(values, w, h):
    x, y, u, v = values
    _check(all(type(n) is int for n in values) and 0 <= x < u <= w and 0 <= y < v <= h,
           "外廓或禁区超出板框")
    return x, y, u, v


def _geometry(board, w, h, windows):
    bodies, pins = {}, {}
    _check(0 < len(board["parts"]) <= 128 and len(board["pads"]) <= 1024, "器件或焊盘数量异常")
    for part in board["parts"]:
        ref = part["ref"]
        _check(re.fullmatch(r"[A-Z0-9]{1,14}", ref) and ref not in bodies, "位号不支持或重复")
        for key in ("side", "layer"):
            value = part.get(key, "Top")
            _check(value == "Top" or (type(value) is int and value == 1), "仅支持顶面器件")
        bodies[ref] = _box(part["box"], w, h)
        pins[ref] = {}
    for pad in board["pads"]:
        ref, pin = pad["ref"], pad["pin"]
        _check(ref in pins and isinstance(pin, str) and pin and pin not in pins[ref],
               "焊盘位号未知或脚号重复")
        x, y = pad["at"]
        a, b = pad["size"]
        l, d, r, t = bodies[ref]
        _check(all(type(n) is int for n in (x, y, a, b)) and min(a, b) > 0 and
               min(x-l, r-x)*2 >= a and min(y-d, t-y)*2 >= b, "器件外廓未覆盖焊盘 "+ref)
        pins[ref][pin] = (x, y)
    obstacles = [(box, 0) for box in bodies.values()]
    obstacles += [(_box(box, w, h), 0) for box in board.get("keepouts", [])]
    obstacles += [((x-hx, y-hy, x+hx, y+hy), radius) for (x, y), hx, hy, radius, _ in windows]
    for _, x, y, diameter, _ in board.get("vias", []):
        _check(all(type(n) is int for n in (x, y, diameter)) and diameter > 0 and
               0 <= x <= w and 0 <= y <= h, "过孔尺寸或坐标错误")
        obstacles.append(((x, y, x, y), diameter/2))
    for ref in bodies:
        _check("1" in pins[ref], "缺少 1 脚 "+ref)
    return bodies, pins, obstacles


def _nearby(body, span, rise, target, clearance, step):
    """Centre on the owning body or pin first. Try all four faces and nearby offsets."""
    l, b, r, t = body
    x, y = target
    left, bottom = x-span//2, y-rise//2
    for gap in (clearance+step, clearance+2*step, clearance, clearance+3*step):
        shifts = (0, -step, step, -2*step, 2*step)
        # Along each face also try corner alignments, including the outside corner.
        for a in (*(left+n for n in shifts), l, r-span, l-span, r):
            for d in (t+gap, b-gap-rise):
                yield a, d, a+span, d+rise
        for d in (*(bottom+n for n in shifts), b, t-rise, b-rise, t):
            for a in (r+gap, l-gap-span):
                yield a, d, a+span, d+rise


def _place(board, w, h, windows, height, width, clearance):
    bodies, pins, obstacles = _geometry(board, w, h, windows)
    centres = [p for row in pins.values() for p in row.values()]
    half = (width+1)//2
    radius = (3*width+1)//2
    glyph = round(height*3/4)
    pitch = glyph + width + max(clearance, width)
    choices = {}
    _check(len(obstacles)*len(bodies) <= 100000, "布局规模超出搜索预算")
    for ref, body in bodies.items():
        pin = pins[ref]["1"]
        middle = ((body[0]+body[2])//2, (body[1]+body[3])//2)
        for mark in (True, False):
            if mark:
                span = rise = 2*radius
            else:
                span, rise = glyph+2*half+pitch*(len(ref)-1), height+2*half
            options = {}
            for box in _nearby(body, span, rise, pin if mark else middle, clearance, width):
                l, b, r, t = box
                if min(l, b, w-r, h-t) < clearance:
                    continue
                x, y = l+span//2, b+rise//2
                if mark:
                    distance = dist((x, y), pin)
                    if any(dist((x, y), p) <= distance for p in centres if p != pin):
                        continue
                else:
                    # The nearest component to the label centre must be its owner.
                    center = (x, y, x, y)
                    distance = _gap(center, body)
                    if any(_gap(center, other) <= distance for key, other in bodies.items() if key != ref):
                        continue
                if all(_gap(box, core) >= clearance+rad for core, rad in obstacles):
                    # Prefer alignment. Reserve a little extra air where space permits.
                    bias = abs(_gap(box, body)-clearance-width)
                    options[box] = distance+1.5*bias+dist((x, y), pin if mark else middle)/2
            name = "一脚标记" if mark else "位号"
            _check(options, f"{ref} {name}在给定净距下无可用位置")
            choices[ref, mark] = sorted(options, key=options.get)

    # Place the most constrained items first. Never drop a mark on backtracking.
    ordered = sorted(choices, key=lambda k: (len(choices[k]), k))
    placed = {}
    budget = 30000

    def search(index):
        nonlocal budget
        if index == len(ordered):
            return True
        key = ordered[index]
        for box in choices[key]:
            budget -= 1
            _check(budget >= 0, "丝印布局搜索预算耗尽")
            if all(_gap(box, other) >= clearance for other in placed.values()):
                placed[key] = box
                if search(index+1):
                    return True
                del placed[key]
        return False

    _check(search(0), "位号与一脚标记无法同时满足净距")
    labels = []
    for ref in sorted(bodies):
        box = placed[ref, False]
        x, y, _, _ = placed[ref, True]
        labels.append(dict(ref=ref, origin_um=[box[0]+half, box[1]+half], box_um=list(box),
                           width_um=width, height_um=height, rotation=0, pitch_um=pitch,
                           pin1_um=list(pins[ref]["1"]), marker_um=[x+radius, y+radius],
                           marker_diameter_um=2*radius))
    return labels


def _render(labels, width, height):
    diameter = labels[0]["marker_diameter_um"]
    rows = ["G04 Layer: TopSilkscreenLayer*", "G04 CopperPact candidate for review*",
            "%FSLAX45Y45*%", "%MOMM*%", f"%ADD10C,{width/1000:.3f}*%",
            f"%ADD11C,{diameter/1000:.3f}*%", "G75*", "G54D10*"]
    for label in labels:
        rows.append("G04 Reference "+label["ref"]+"*")
        x, y = label["origin_um"]
        for char in label["ref"]:
            for stroke in _FONT[char].split():
                for i in range(0, len(stroke), 2):
                    u = x+round(height*int(stroke[i])/8)
                    v = y+round(height*int(stroke[i+1])/8)
                    rows.append(f"G01X{100*u}Y{100*v}D0{1 if i else 2}*")
            x += label["pitch_um"]
    rows.append("G54D11*")
    for label in labels:
        x, y = label["marker_um"]
        rows.append("G04 Pin 1 "+label["ref"]+"*")
        rows.append(f"G01X{100*x}Y{100*y}D03*")
    return ("\n".join([*rows, "M02*", ""])).encode("ascii")


def legend(board, raw_zip_bytes, *, width=180, height=1250, clearance=180):
    """Return standalone GTO bytes and placement evidence without changing the source."""
    try:
        _check(board["unit"] == "um" and all(type(n) is int and 0 < n <= 1000000
               for n in (width, height, clearance)) and height >= max(8, 5*width),
               "需要正整数微米，字高至少为线宽的五倍")
        layers = _read_layers(raw_zip_bytes)
        w, h = _outline(layers["GKO"], board)
        windows = _openings(layers["GTS"], board, False)
        _openings(layers["GBS"], board, True)
        labels = _place(board, w, h, windows, height, width, clearance)
        raw = _render(labels, width, height)
        ink = _parse(raw, "GTO")
        check = _measure(ink, windows, w, h)
        _check(check["min_width_um"] == width and check["flashes"] == len(labels)
               and min(check["min_mask_gap_um"], check["min_edge_gap_um"]) >= clearance,
               "候选光绘复测不符")
        return raw, dict(unit="um", status="review_required", release_allowed=False, labels=labels,
                         width_um=width, height_um=height, clearance_um=clearance, measured=check,
                         review=["仅含顶面位号和一脚标记。须逐项核对原丝印图案、极性及说明。",
                                 "核实器件实际外廓、装配方向、字形和制版要求。"])
    except (BadZipFile, RuntimeError, OSError, EOFError, ZlibError, TypeError, KeyError,
            AttributeError, OverflowError) as exc:
        raise ValueError("板级数据或原生压缩包无效") from exc
