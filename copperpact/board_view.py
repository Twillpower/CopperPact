"""Self-contained, top-view SVG of a two-layer review candidate."""
from collections import defaultdict
from html import escape
from math import floor, log10
from textwrap import wrap
from unicodedata import east_asian_width

from .board_cam import _mm, _validate


_INK, _PAPER, _BOARD = "#122f37", "#f4f7f6", "#103537"
_TRACK = {1: "#ff7959", 2: "#50b6ff"}
_PAD, _VIA, _BODY = "#ffcf67", "#79ead4", "#d3e9df"


def _text(value):
    if not value.isprintable():
        raise ValueError("图面标注含控制字符")
    return escape(value)


def _position(box, length, pads, scale, board, obstacles):
    """Try free space around the part before reducing the in-body label size."""
    l, b, r, t = box
    # Reserve outer labels immediately so that later ones cannot overwrite them.
    dx, dy = (length+0.4)*10/scale, 13/scale
    x, y = (l+r)/2, (b+t)/2
    gap = 4/scale
    for a, c in ((x, t+dy+gap), (x, b-dy-gap), (l-dx-gap, y), (r+dx+gap, y)):
        if dx <= a <= board[2]-dx and dy <= c <= board[3]-dy and not any(
                u < a+dx and a-dx < s and v < c+dy and c-dy < z for u, v, s, z in obstacles):
            obstacles.append((a-dx, c-dy, a+dx, c+dy))
            return a, c, 20, False, False
    best = None
    for vertical in (False, True):
        width, height = (1.2, length) if vertical else (length, 1.2)
        size = min(21 / scale, .88 * (r-l) / width, .88 * (t-b) / height)
        for factor in (1, .75, .55):
            font = size * factor
            dx, dy = font * width / 2, font * height / 2
            for x in ((l+r)/2, l+dx*1.05, r-dx*1.05):
                for y in ((b+t)/2, t-dy*1.05, b+dy*1.05):
                    touched = sum(a < x+dx and x-dx < c and d < y+dy and y-dy < e
                                  for a, d, c, e in pads)
                    rank = (-touched, font, not vertical, -abs(x-(l+r)/2)-abs(y-(b+t)/2))
                    if best is None or rank > best[0]:
                        best = (rank, x, y, font * scale, vertical)
    return (*best[1:], True)


def _label(x, y, size, text, *, anchor="middle", angle=0, color=_INK, bold=False):
    return (f'<text transform="translate({x:.5f} {y:.5f}) rotate({angle})"'
            f' y="{size*.34:g}" font-size="{size:g}" text-anchor="{anchor}" fill="{color}"'
            f' font-weight="{600 if bold else 400}">{_text(text)}</text>')


def _pth_bands(board, pth):
    """Compare concentric nominal diameters at the same magnification within each row."""
    keys = ("old_drill", "old_land", "drill", "land", "mask", "ring", "remaining",
            "minimum", "lower", "upper", "offset", "loss")
    by_pin = {(p["ref"], p["pin"]): p for p in board["pads"]}
    groups = defaultdict(list)
    for change in pth["changes"]:
        key = change["ref"], change["pin"]
        pad = by_pin.pop(key, None)
        if (not pad or not pad["drill"] or pad.get("shape", "circle") != "circle"
                or pad["drill"] != change["drill"] or pad["size"] != [change["land"]]*2
                or change["mask"] != change["land"] + 2*board["rules"]["mask"]):
            raise ValueError("通孔修订与图中焊盘不符")
        groups[tuple(change[k] for k in keys)].append(".".join(key))
    if not groups:
        raise ValueError("通孔修订清单为空")

    rows, extra = [], 0
    for values, pins in groups.items():
        sizes = dict(zip(keys, values))
        dims = {k: _mm(v) for k, v in sizes.items()}
        names = "  ".join(pins)
        labels = wrap(names, width=12, break_on_hyphens=False)
        height = 90 + 20*(len(labels)-1)
        mid = height/2
        rows.extend([
            f'<g data-pth="review" transform="translate(0 {110+extra})"><title>{_text(names)}</title>',
            f'<rect x="56" width="1168" height="{height}" rx="10" fill="{_BOARD}"/>',
            f'<path d="M278 14 V{height-14} M742 14 V{height-14} M972 14 V{height-14}" stroke="#486666"/>',
            _label(76, 21, 18, "通孔修订  ·  mm", anchor="start", color="#fff", bold=True),
            _label(76, height-20, 15, "装配待核实", anchor="start", color=_PAD),
        ])
        rows.extend(_label(76, 46+i*20, 16, name, anchor="start", color=_BODY)
                    for i, name in enumerate(labels))
        scale = 30/max(sizes["old_land"], sizes["land"])
        for x, prefix, title, color in ((329, "old_", "原孔", _BODY), (561, "", "新孔", _PAD)):
            drill, land = prefix+"drill", prefix+"land"
            rows.extend([
                f'<circle cx="{x}" cy="{mid}" r="{sizes[land]*scale:.3f}" fill="{color}"/>',
                f'<circle cx="{x}" cy="{mid}" r="{sizes[drill]*scale:.3f}" fill="{_BOARD}"/>',
                _label(x+44, mid-13, 17, title+" Ø"+dims[drill], anchor="start", color=color, bold=True),
                _label(x+44, mid+13, 16, "铜盘 Ø"+dims[land], anchor="start", color=color),
            ])
        rows.extend([
            f'<path d="M488 {mid} h22 m-8 -8 l8 8 -8 8" fill="none" stroke="{_VIA}" stroke-width="2"/>',
            _label(763, mid-24, 16, "双面开窗 Ø"+dims["mask"], anchor="start", color=_BODY),
            _label(763, mid, 16, f'成品孔 {dims["lower"]}–{dims["upper"]}', anchor="start", color="#fff"),
            _label(763, mid+24, 16, "标称孔环 "+dims["ring"], anchor="start", color=_BODY),
            _label(993, mid-24, 17, "剩余孔环 "+dims["remaining"], anchor="start", color=_VIA, bold=True),
            _label(993, mid, 16, "单边要求 ≥ "+dims["minimum"], anchor="start", color="#fff"),
            _label(993, mid+24, 14, f'偏心 {dims["offset"]}  ·  铜损 {dims["loss"]}', anchor="start", color=_BODY),
            '</g>',
        ])
        extra += height+14
    return rows, extra


def svg(board, *, marks=(), pth=None):
    """Use one physical coordinate system for both layers; text stays upright in screen space."""
    outlines = _validate(board)
    _, _, w, h = board["board"]
    parts, pads, vias = board["parts"], board["pads"], board["vias"]
    reverse = {p["ref"] for p in parts if p.get("side") == "Bottom"}
    scale = min(1072/w, 1260/h)
    left = (1280 - w*scale) / 2
    bands, extra = _pth_bands(board, pth) if pth is not None else ([], 0)
    top = 128 + extra
    bottom = top + h*scale
    height = round(bottom + 132)
    rows = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 {height}"'
        f' width="1280" height="{height}" role="img"'
        ' font-family="Microsoft YaHei, PingFang SC, Noto Sans CJK SC, sans-serif">',
        '<title>双层 PCB 评审图</title>',
        '<desc>从顶面观察。左下为原点，底层无镜像。仅供核对布局和走线。</desc>',
        f'<rect width="1280" height="{height}" fill="{_PAPER}"/>',
        _label(56, 42, 28, "双层 PCB 评审图", anchor="start", bold=True),
        _label(1224, 42, 19, f"{len(parts)} 个器件    ·    {len(pads)} 个焊盘    ·    {len(vias)} 个过孔",
               anchor="end"),
        '<path d="M56 96 H1224" stroke="#bbcdc9"/>',
        _label(56, 75, 16, "顶视图    ·    左下角为原点    ·    底层未镜像" +
               ("    ·    蓝色虚框及蓝色盘为底贴" if reverse else ""), anchor="start", color="#486666"),
        _label(1224, 75, 16, "离线预览    ·    待复核", anchor="end", color="#486666"),
    ]
    # The dimensions, track widths, pad sizes and holes are all drawn in whole
    # micrometres. The sole Y inversion maps the board origin to the lower left.
    rows.append(f'<g transform="translate({left:.6f} {bottom:.6f}) scale({scale:.12g} {-scale:.12g})">')
    rows.append(f'<rect width="{w}" height="{h}" fill="{_BOARD}"/>')
    base = 10 ** max(0, floor(log10(72/scale)))
    pitch = next(base*n for n in (1, 2, 5, 10) if base*n*scale >= 72)
    rows.append(f'<g stroke="#244949" stroke-width="{1/scale:g}">')
    rows.extend(f'<path d="M{x} 0 V{h}"/>' for x in range(pitch, w, pitch))
    rows.extend(f'<path d="M0 {y} H{w}"/>' for y in range(pitch, h, pitch))
    rows.append("</g>")
    review = board.get("routing_review", {})
    plane = review.get("plane", {})
    count = plane.get("strips", 0)
    if count:
        rows.append('<g data-plane="2" stroke="#21545a" stroke-linecap="round">')
        for net, _, thickness, x, y, u, v in board["lines"][-count:]:
            rows.append(f'<path d="M{x} {y} L{u} {v}" stroke-width="{thickness}">'
                        f'<title>{_text(net)} · 底层参考铜</title></path>')
        rows.append("</g>")
        for item in plane["covered"]:
            x, y, r, t = item["box"]
            rows.append(f'<rect x="{x}" y="{y}" width="{r-x}" height="{t-y}" fill="none" '
                        f'stroke="#8ef2cb" stroke-width="{1.5/scale:g}" stroke-dasharray="{5/scale:g} {4/scale:g}">'
                        '<title>回流覆盖检查范围</title></rect>')
    obstacles = []
    for side in (2, 1):
        rows.append(f'<g data-layer="{side}" stroke="{_TRACK[side]}" stroke-linecap="round">')
        for net, layer, thickness, x, y, u, v in board["lines"][:len(board["lines"])-count]:
            if layer == side:
                q = thickness/2
                obstacles.append((min(x,u)-q, min(y,v)-q, max(x,u)+q, max(y,v)+q))
                rows.append(f'<path d="M{x} {y} L{u} {v}" stroke-width="{thickness}">'
                            f'<title>{_text(net)} · {thickness} µm</title></path>')
        rows.append("</g>")
    occupied = defaultdict(list)
    for pad in pads:
        ref, pin = pad["ref"], pad["pin"]
        x, y = pad["at"]
        a, b = pad["size"]
        d = pad["drill"]
        occupied[ref].append(outlines.get((ref, pin), (x-a/2, y-b/2, x+a/2, y+b/2)))
        color = "#b2dcff" if ref in reverse else _PAD
        rows.append(f'<g fill="{color}"><title>{_text(ref)}.{_text(pin)} · {_text(pad["net"] or "NC")}</title>')
        shape = pad.get("shape","circle" if d else "rect")
        if shape == "polygon":
            points = " ".join(f"{u},{v}" for u, v in pad["polygon"])
            rows.append(f'<polygon points="{points}"/>')
        elif shape == "circle":
            rows.append(f'<circle cx="{x}" cy="{y}" r="{a/2}"/>')
        else:
            arc = f' rx="{min(a,b)/2}"' if shape == "oval" else ""
            rows.append(f'<rect x="{x-a/2}" y="{y-b/2}" width="{a}" height="{b}"{arc}/>')
        if d:
            rows.append(f'<circle cx="{x}" cy="{y}" r="{d/2}" fill="{_PAPER}"/>')
        rows.append("</g>")
    for net, x, y, diameter, drill in vias:
        q = diameter/2
        obstacles.append((x-q, y-q, x+q, y+q))
        rows.append(f'<circle cx="{x}" cy="{y}" r="{diameter/2}" fill="{_VIA}">'
                    f'<title>{_text(net)} · Ø {drill} µm</title></circle>')
        rows.append(f'<circle cx="{x}" cy="{y}" r="{drill/2}" fill="{_PAPER}"/>')
    for part in parts:
        box, ref = part.get("box"), part["ref"]
        if (type(box) is not list or len(box) != 4 or any(type(i) is not int for i in box)
                or not (0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h)):
            raise ValueError("器件外廓无效 " + ref)
        l, b, r, t = box
        obstacles.append(box)
        side = "底面" if ref in reverse else "顶面"
        color = _TRACK[2] if ref in reverse else _BODY
        dash = f' stroke-dasharray="{6/scale:g} {4/scale:g}"' if ref in reverse else ""
        rows.append(f'<rect x="{l}" y="{b}" width="{r-l}" height="{t-b}" fill="none"'
                    f' stroke="{color}" stroke-width="{1.5/scale:g}"{dash}>'
                    f'<title>{_text(ref)} · {_text(part["mpn"])} · {side} {part["rotation"]}°</title></rect>')
    for mark in marks:
        obstacles.append(mark["box"])
        title = _text(f'{mark["ref"]}.{mark["pin"]} · {mark["text"]} · {mark["net"] or "NC"}')
        rows.append(f'<g stroke="#fff" stroke-linecap="round"><title>{title}</title>')
        for width, x, y, u, v in mark["lines"]:
            rows.append(f'<path d="M{x} {y} L{u} {v}" stroke-width="{width}"/>')
        rows.append("</g>")
    rows.append("</g>")
    for part in parts:
        ref = part["ref"]
        length = sum(1.1 if east_asian_width(c) in "WF" else .78 for c in ref)
        x, y, font, rotate, inside = _position(
            part["box"], length, occupied[ref], scale, board["board"], obstacles)
        px, py = left+x*scale, bottom-y*scale
        if inside:
            size = font * length
            a, b = (font*1.2, size) if rotate else (size, font*1.2)
            rows.append(f'<rect x="{px-a/2}" y="{py-b/2}" width="{a}" height="{b}"'
                        f' fill="{_BOARD}" opacity=".85"/>')
        rows.append(_label(px, py, font, ref, angle=-90 if rotate else 0, color="#fff", bold=True))
    edge = bottom+24
    right = 1280-left
    rows.extend([
        f'<path d="M{left} {edge-6} v12 m0 -6 H{right} m0 -6 v12 '
        f'M{left-30} {top} h12 m-6 0 V{bottom} m-6 0 h12" fill="none" stroke="#5e7978"/>',
        _label(640, edge+20, 16, f"{w/1000:.8g} mm"),
        _label(left-46, (top+bottom)/2, 16, f"{h/1000:.8g} mm", angle=-90),
    ])
    for i, (color, name) in enumerate(((_TRACK[1], "顶层走线"), (_TRACK[2], "底层走线"),
                                       (_PAD, "焊盘"), (_VIA, "过孔"), (_BODY, "器件外框"))):
        x, y = 130 + 230*i, height-39
        rows.append(f'<rect x="{x}" y="{y-12}" width="38" height="24" rx="4" fill="{_BOARD}"/>')
        if i < 2:
            rows.append(f'<path d="M{x+7} {y} h24" stroke="{color}" stroke-width="5" stroke-linecap="round"/>')
        elif i == 3:
            rows.append(f'<circle cx="{x+19}" cy="{y}" r="6" fill="{_PAPER}" stroke="{color}" stroke-width="4"/>')
        else:
            rows.append(f'<rect x="{x+9}" y="{y-6}" width="20" height="12" stroke="{color}"'
                        f' fill="{color if i == 2 else "none"}" stroke-width="2"/>')
        rows.append(_label(x+50, y, 18, name, anchor="start", bold=True))
    rows.extend(bands)
    rows.append("</svg>")
    return "\n".join(rows)
