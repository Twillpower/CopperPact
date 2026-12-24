"""Self-contained, top-view SVG of a two-layer review candidate."""
from collections import defaultdict
from html import escape
from math import floor, log10
from textwrap import wrap
from unicodedata import east_asian_width

from .board_cam import _mm, _validate
from .contract import digest


_INK, _PAPER, _BOARD = "#122f37", "#f4f7f6", "#103537"
_TRACK = {1: "#ff7959", 2: "#50b6ff"}
_PAD, _VIA, _BODY = "#ffcf67", "#79ead4", "#d3e9df"
_WINDOW = "#56f5f1"


def _text(value):
    if not value.isprintable():
        raise ValueError("图面标注含控制字符")
    return escape(value)


def _position(box, length, pads, scale, board, obstacles, strokes=()):
    """Try free space around the part before reducing the in-body label size."""
    l, b, r, t = box
    # Reserve outer labels immediately so that later ones cannot overwrite them.
    dx, dy = (length+0.4)*10/scale, 13/scale
    x, y = (l+r)/2, (b+t)/2
    gap = 4/scale
    # The expanded ink can overhang the body. Keep the label centred on
    # the part but start the search outside its actual stroke envelope.
    left, low, right, high = l, b, r, t
    for u, v, s, z in strokes:
        left, low, right, high = min(left,u), min(low,v), max(right,s), max(high,z)
    for a, c in ((x, high+dy+gap), (x, low-dy-gap), (left-dx-gap, y), (right+dx+gap, y)):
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


def _mask_note(board, by_pin, masks, rows, y):
    """Keep the explicit top openings separate from the two-sided through holes."""
    if type(masks) is not list:
        raise ValueError("贴片阻焊清单无效")
    if not masks:
        return 0
    top = {p["ref"] for p in board["parts"]
           if p["assembly"] == "smd" and p.get("side", "Top") == "Top"}
    pins = defaultdict(list)
    expansion = board["rules"]["mask"]
    for item in masks:
        if type(item) is not dict or not all(type(item.get(k)) is str for k in ("ref", "pin")):
            raise ValueError("贴片阻焊修订缺少位号或脚号")
        key = item["ref"], item["pin"]
        pad = by_pin.pop(key, None)
        if (not pad or key[0] not in top or pad["drill"] or pad.get("shape", "rect") != "rect"
                or type(item.get("expansion")) is not int or item["expansion"] != expansion):
            raise ValueError("贴片阻焊修订与顶层矩形焊盘或外扩量不符")
        pins[key[0]].append(key[1])
    names = "   ".join(f'{ref}（{"、".join(numbers)}）' for ref, numbers in pins.items())
    note = f"顶层贴片阻焊单边外扩 {expansion} µm   ·   {names}"
    labels = wrap(note, width=52, break_on_hyphens=False)
    rows.append(f'<g data-mask="review"><title>{_text(note)}</title>')
    rows.extend(_label(56, y+22*i, 16, line, anchor="start", bold=True)
                for i, line in enumerate(labels))
    rows.append(_label(1224, y, 16, "开窗圆角待实测   ·   不得制造", anchor="end", color="#963519", bold=True))
    rows.append("</g>")
    return 22*len(labels)


def _pth_bands(board, pth):
    """Compare nominal sizes at the same magnification within each row."""
    keys = ("old_drill", "old_land", "drill", "land", "mask", "ring", "remaining",
            "minimum", "lower", "upper", "offset", "loss")
    by_pin = {(p["ref"], p["pin"]): p for p in board["pads"]}
    groups = defaultdict(lambda: defaultdict(list))
    for change in pth["changes"]:
        key = change["ref"], change["pin"]
        pad = by_pin.pop(key, None)
        shape = change.get("shape", "circle")
        if (not pad or not pad["drill"] or shape not in ("rect", "circle")
                or pad.get("shape", "circle") != shape
                or pad["drill"] != change["drill"] or pad["size"] != [change["land"]]*2
                or change["mask"] != change["land"] + 2*board["rules"]["mask"]):
            raise ValueError("通孔修订与图中焊盘不符")
        groups[tuple(change[k] for k in keys)][shape].append(key)
    if not groups:
        raise ValueError("通孔修订清单为空")

    rows, extra = [], 0
    for values, pins in groups.items():
        sizes = dict(zip(keys, values))
        dims = {k: _mm(v) for k, v in sizes.items()}
        square = "rect" in pins
        mixed = len(pins) == 2
        shapes = [s for s in ("rect", "circle") if s in pins]
        names = []
        for shape in shapes:
            prefix = "方盘 " if shape == "rect" else "圆盘 " if mixed else ""
            group = pins[shape]
            label = "  ".join(".".join(key) for key in group)
            if mixed and len(group) > 1 and len({ref for ref, _ in group}) == 1:
                label = group[0][0] + "（" + "、".join(pin for _, pin in group) + "）"
            names.append(prefix+label)
        labels = [line for name in names for line in wrap(name, width=12, break_on_hyphens=False)]
        height = 90 + 20*(len(labels)-len(shapes))
        mid = height/2
        rows.extend([
            f'<g data-pth="review" transform="translate(0 {110+extra})"><title>{_text("  ".join(names))}</title>',
            f'<rect x="56" width="1168" height="{height}" rx="10" fill="{_BOARD}"/>',
            f'<path d="M278 14 V{height-14} M742 14 V{height-14} M972 14 V{height-14}" stroke="#486666"/>',
            _label(76, 16 if mixed else 21, 18, "通孔修订  ·  mm", anchor="start", color="#fff", bold=True),
            _label(76, height-(15 if mixed else 20), 15, "装配待核实", anchor="start", color=_PAD),
        ])
        rows.extend(_label(76, (36 if mixed else 46)+i*20, 16, name, anchor="start", color=_BODY)
                    for i, name in enumerate(labels))
        scale = (17 if mixed else 30)/max(sizes["old_land"], sizes["land"])
        for x, prefix, title, color in ((329, "old_", "原孔", _BODY), (561, "", "新孔", _PAD)):
            drill, land = prefix+"drill", prefix+"land"
            radius = sizes[land]*scale
            for shape in shapes:
                cy = mid if not mixed else mid+(-20 if shape == "rect" else 20)
                if shape == "rect":
                    rows.append(f'<rect x="{x-radius:.3f}" y="{cy-radius:.3f}" width="{2*radius:.3f}" '
                                f'height="{2*radius:.3f}" fill="{color}"/>')
                else:
                    rows.append(f'<circle cx="{x}" cy="{cy}" r="{radius:.3f}" fill="{color}"/>')
                rows.append(f'<circle cx="{x}" cy="{cy}" r="{sizes[drill]*scale:.3f}" fill="{_BOARD}"/>')
            rows.extend([
                _label(x+44, mid-13, 17, title+" Ø"+dims[drill], anchor="start", color=color, bold=True),
                _label(x+44, mid+13, 16, ("盘宽 " if square else "铜盘 Ø")+dims[land], anchor="start", color=color),
            ])
        rows.extend([
            f'<path d="M488 {mid} h22 m-8 -8 l8 8 -8 8" fill="none" stroke="{_VIA}" stroke-width="2"/>',
            _label(763, mid-24, 16, ("双面窗宽 " if square else "双面开窗 Ø")+dims["mask"], anchor="start", color=_BODY),
            _label(763, mid, 16, f'成品孔 {dims["lower"]}–{dims["upper"]}', anchor="start", color="#fff"),
            _label(763, mid+24, 16, "标称孔环 "+dims["ring"], anchor="start", color=_BODY),
            _label(993, mid-24, 17, "剩余孔环 "+dims["remaining"], anchor="start", color=_VIA, bold=True),
            _label(993, mid, 16, "单边要求 ≥ "+dims["minimum"], anchor="start", color="#fff"),
            _label(993, mid+24, 14, f'偏心 {dims["offset"]}  ·  铜损 {dims["loss"]}', anchor="start", color=_BODY),
            '</g>',
        ])
        extra += height+14
    extra += _mask_note(board, by_pin, pth.get("masks", []), rows, 120+extra)
    return rows, extra


def _window_review(board, pth, scale):
    """Group by actual board dimensions. A two-sided window has one coincident top-view edge."""
    windows = pth["rect_windows"]
    if type(windows) is not list or not windows:
        raise ValueError("矩形开窗清单无效")
    by_pin = {(p["ref"], p["pin"]): p for p in board["pads"]}
    top = {p["ref"] for p in board["parts"] if p.get("side", "Top") == "Top"}
    expansion = board["rules"]["mask"]
    groups, bounds = defaultdict(list), defaultdict(list)
    paths = [f'<g data-window="edges" fill="none" stroke="{_WINDOW}" stroke-width="{1.6/scale:.8g}">']
    for item in windows:
        if (type(item) is not dict or set(item) != {"ref", "pin", "faces"}
                or not all(type(item[k]) is str for k in ("ref", "pin"))):
            raise ValueError("矩形开窗明细无效")
        key = item["ref"], item["pin"]
        pad = by_pin.pop(key, None)
        if (not pad or key[0] not in top or pad.get("shape", "circle" if pad["drill"] else "rect") != "rect"
                or item["faces"] != (["GTS", "GBS"] if pad["drill"] else ["GTS"])):
            raise ValueError("矩形开窗重复或与图中焊盘、板面不符")
        x, y = pad["at"]
        w, h = (n+2*expansion for n in pad["size"])
        face = "双面" if pad["drill"] else "顶面"
        name = ".".join(key)
        groups[face, w, h].append(name)
        bounds[key[0]].append((x-w/2, y-h/2, x+w/2, y+h/2))
        paths.append(f'<rect x="{x-w/2}" y="{y-h/2}" width="{w}" height="{h}">'
                     f'<title>{_text(name)} · {face}直角开窗 · {w} × {h} µm</title></rect>')
    paths.append("</g>")

    lines = [(face, w, h, line) for (face, w, h), names in groups.items()
             for line in wrap("  ".join(names), width=24, break_on_hyphens=False)]
    height = max(124, 48+24*len(lines))
    mid = height/2
    rows = [
        '<g data-window="review" transform="translate(0 110)">',
        f'<rect x="56" width="1168" height="{height}" rx="10" fill="{_BOARD}"/>',
        f'<path d="M294 14 V{height-14} M986 14 V{height-14}" stroke="#486666"/>',
        _label(76, mid-38, 19, "直角阻焊开窗", anchor="start", bold=True, color="#fff"),
        _label(76, mid-10, 16, f"青线 · 单边外扩 {expansion} µm", anchor="start", color=_WINDOW),
        _label(76, mid+14, 15, "顶视图 · 双面窗轮廓重合", anchor="start", color=_BODY),
        _label(76, mid+39, 15, "导出待验证 · 不得制造", anchor="start", color=_PAD, bold=True),
        _label(316, 23, 17, "用原生负扩展关闭自动开窗，改用阻焊层实心矩形填充", anchor="start",
               color="#fff", bold=True),
        _label(1105, mid-39, 16, "角部放大示意", color=_BODY),
        f'<path d="M1020 {mid+20} v-14 q0 -26 26 -26 h22 M1142 {mid+20} v-40 h48" '
        f'fill="none" stroke="{_WINDOW}" stroke-width="3"/>',
        f'<path d="M1033 {mid+20} v-27 h35 v27 Z M1155 {mid+20} v-27 h35 v27 Z" fill="{_PAD}"/>',
        f'<path d="M1090 {mid} h28 m-8 -8 l8 8 -8 8" fill="none" stroke="#fff" stroke-width="2"/>',
        _label(1044, mid+39, 15, "圆角对照", color=_BODY),
        _label(1166, mid+39, 15, "目标直角", color=_WINDOW),
    ]
    for i, (face, w, h, names) in enumerate(lines):
        y = mid+15+24*(i-(len(lines)-1)/2)
        rows.extend([_label(316, y, 16, face, anchor="start", color=_WINDOW, bold=True),
                     _label(380, y, 16, f"{_mm(w)} × {_mm(h)} mm", anchor="start", color=_BODY),
                     _label(586, y, 16, names, anchor="start", color="#fff")])
    # The rectangular mask list alone does not identify drill and annulus
    # changes. Show the validated targets even for round pads in the same job.
    holes = defaultdict(list)
    for change in pth.get("changes", ()):
        key = tuple(change[k] for k in ("drill", "land", "mask", "remaining", "minimum"))
        holes[key].append(change["ref"]+"."+change["pin"])
    if holes:
        height += 22
        rows.append(_label(56, height, 16, "通孔目标  ·  mm     整排插装与实际公差待核实",
                           anchor="start", bold=True))
        for values, names in holes.items():
            d, land, mask, ring, minimum = map(_mm, values)
            pins = wrap("  ".join(names), width=29, break_on_hyphens=False)
            top = height+14
            height = top+10+22*len(pins)
            y = (top+height)/2
            rows.extend(['<g data-hole-target="review">',
                         f'<rect x="56" y="{top}" width="1168" height="{height-top}" rx="5" fill="#dcebe8"/>',
                         _label(417, y, 16, "孔径 "+d, anchor="start", bold=True),
                         _label(563, y, 16, "盘宽 "+land, anchor="start"),
                         _label(700, y, 16, "窗宽 "+mask, anchor="start"),
                         _label(845, y, 16, "预算余环 "+ring, anchor="start", bold=True),
                         _label(1036, y, 16, "要求 ≥ "+minimum, anchor="start")])
            rows.extend(_label(72, top+16+22*i, 16, label, anchor="start") for i, label in enumerate(pins))
            rows.append("</g>")
    rows.append("</g>")
    return rows, height+14, paths, bounds


def _frame_direction(strokes):
    # The first four projected strokes form the frame. Use physical +Y up, before SVG inversion.
    edges = [(tuple(row[1:3]), tuple(row[3:5])) for row in strokes[:4]]
    if (len({a for a, _ in edges}) != 4 or
            any(b != c or (a[0] != b[0] and a[1] != b[1])
                for (a, b), (c, _) in zip(edges, edges[1:]+edges[:1]))):
        raise ValueError("丝印外框四段未按行笔方向闭合")
    area = sum(x*v-y*u for (x, y), (u, v) in edges)
    if not area:
        raise ValueError("丝印外框方向不明")
    return "顺时针" if area < 0 else "逆时针"


def _silk_indexes(board, indexes, bands, y_note, *, winding=False):
    """Use the approved outline and index strokes directly, including sub-micrometre values."""
    _, _, w, h = board["board"]
    targets = {(p["ref"], p["pin"]) for p in board["pads"]
               if p["drill"] and p.get("shape") == "rect" and p["size"][0] == p["size"][1]}
    paths, bounds, names = [], defaultdict(list), []
    for item in indexes:
        if (type(item) is not dict or not all(type(item.get(k)) is str for k in ("ref", "pin"))
                or (item["ref"], item["pin"]) not in targets):
            raise ValueError("丝印标记与图中方盘脚号不符或重复")
        targets.remove((item["ref"], item["pin"]))
        name = item["ref"]+"."+item["pin"]
        strokes = item.get("strokes")
        if type(strokes) not in (list, tuple) or not strokes:
            raise ValueError("丝印标记缺少实际线段")
        paths.append(f'<g data-index="silk" stroke="#fff" stroke-linecap="round">'
                     f'<title>{_text(name)} · 顶层丝印外框与三角标识</title>')
        for stroke in strokes:
            if (type(stroke) not in (list, tuple) or len(stroke) != 5
                    or not all(type(n) in (int, float) for n in stroke)):
                raise ValueError("丝印标记线段无效")
            width, x, y, u, v = stroke
            if not (0 < width <= min(w, h) and (x, y) != (u, v)
                    and width/2 <= x <= w-width/2 and width/2 <= u <= w-width/2
                    and width/2 <= y <= h-width/2 and width/2 <= v <= h-width/2):
                raise ValueError("丝印标记线段无效或越界")
            q = width/2
            bounds[item["ref"]].append((min(x, u)-q, min(y, v)-q, max(x, u)+q, max(y, v)+q))
            paths.append(f'<path d="M{x} {y} L{u} {v}" stroke-width="{width}"/>')
        paths.append("</g>")
        names.append(name+" 外框"+_frame_direction(strokes) if winding else name)
    note = ("顶层丝印   ·   " + "、".join(names) + "行笔，保留外侧三角标识" if winding else
            "顶层丝印   ·   方盘 " + "、".join(names) + " 的分隔线改为外侧三角标识")
    labels = wrap(note, width=66, break_on_hyphens=False)
    bands.extend(_label(56, y_note+22*i, 16, line, anchor="start", bold=True, color="#146357")
                 for i, line in enumerate(labels))
    return paths, bounds, 22*len(labels)


def _label_targets(parts, rows, w, h):
    from .board_text import dimensions
    if type(rows) is not list or not rows or len(rows) != len(parts):
        raise ValueError("位号排位表不完整")
    targets = {}
    for part, row in zip(parts, rows):
        if (type(row) is not list or len(row) != 8 or not all(type(i) is int for i in row[1:])
                or row[:3] != [part["ref"], *part["at"]] or row[-1] != part["rotation"]
                or row[0] in targets or not 42 < row[5] <= 100 or row[5] != rows[0][5] or row[6] != 7):
            raise ValueError("位号排位与器件或字号不符")
        ref, _, _, x, y, font, _, _ = row
        a, b = dimensions(ref, font)
        if min(x, y, w-x-a, h-y-b) < 200:
            raise ValueError("位号预留区超出板边限制")
        targets[ref] = x, y, a, b
    return targets


def svg(board, *, marks=(), pth=None, indexes=(), designators=None):
    """Use one physical coordinate system for both layers; text stays upright in screen space."""
    outlines = _validate(board)
    _, _, w, h = board["board"]
    parts, pads, vias = board["parts"], board["pads"], board["vias"]
    reverse = {p["ref"] for p in parts if p.get("side") == "Bottom"}
    scale = min(1072/w, 1260/h)
    left = (1280 - w*scale) / 2
    windows = pth is not None and "rect_windows" in pth
    if pth and "rect_windows" in pth.get("settings", {}) and (
            not windows or pth["settings"]["rect_windows"] != pth["rect_windows"]):
        raise ValueError("矩形开窗与修订约束不符")
    window_paths, window_bounds = [], {}
    if windows:
        if "changes" in pth:
            _pth_bands(board, pth)  # Preserve the hole and mask checks without repeating the old cards.
        bands, extra, window_paths, window_bounds = _window_review(board, pth, scale)
    else:
        bands, extra = _pth_bands(board, pth) if pth is not None else ([], 0)
    index_paths, index_bounds = [], {}
    if indexes:
        index_paths, index_bounds, note_height = _silk_indexes(board, indexes, bands, 120+extra, winding=windows)
        extra += note_height
    targets = {}
    revision = [board, marks, pth, indexes]
    if designators is not None:
        targets = _label_targets(parts, designators, w, h)
        revision.append(designators)
        bands.extend([f'<rect x="56" y="{110+extra}" width="1168" height="44" rx="6" fill="#faebc7"/>',
                      _label(72, 132+extra, 18, f"位号目标   {designators[0][5]} mil   ·   笔宽 7 mil",
                             anchor="start", bold=True),
                      _label(414, 132+extra, 17, "黄色虚框为预留区，字形仅示意。实导后逐组核对字高 ≥ 1.00 mm。",
                             anchor="start")])
        extra += 56
    index_boxes = [box for boxes in index_bounds.values() for box in boxes]
    index_boxes.extend(box for boxes in window_bounds.values() for box in boxes)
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
               ("    ·    蓝色虚框及蓝色盘为底贴" if reverse else "") +
               ("    ·    位号仅供定位" if indexes else ""), anchor="start", color="#486666"),
        _label(1224, 75, 16, ("修订摘要 " + digest(revision)[:12] if windows or targets
                             else "离线预览    ·    待复核"), anchor="end", color="#486666"),
    ]
    # The dimensions, track widths, pad sizes and holes are all drawn in whole
    # micrometres. The sole Y inversion maps the board origin to the lower left.
    physical = f'<g transform="translate({left:.6f} {bottom:.6f}) scale({scale:.12g} {-scale:.12g})">'
    rows.append(physical)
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
    obstacles = list(index_boxes)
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
        if targets:
            x, y, span, rise = targets[ref]
            px, py = left+x*scale, bottom-(y+rise)*scale
            rows.append(f'<rect data-designator="target" x="{px}" y="{py}" width="{span*scale}" '
                        f'height="{rise*scale}" fill="none" stroke="{_PAD}" stroke-width="1.5" '
                        'stroke-dasharray="6 4"/>')
            rows.append(_label(px+span*scale/2, py+rise*scale/2, rise*scale*.71, ref,
                               color="#fff", bold=True))
            continue
        length = sum(1.1 if east_asian_width(c) in "WF" else .78 for c in ref)
        x, y, font, rotate, inside = _position(
            part["box"], length, occupied[ref]+index_boxes, scale, board["board"], obstacles,
            [*index_bounds.get(ref, ()), *window_bounds.get(ref, ())])
        px, py = left+x*scale, bottom-y*scale
        if inside:
            size = font * length
            a, b = (font*1.2, size) if rotate else (size, font*1.2)
            rows.append(f'<rect x="{px-a/2}" y="{py-b/2}" width="{a}" height="{b}"'
                        f' fill="{_BOARD}" opacity=".85"/>')
        rows.append(_label(px, py, font, ref, angle=-90 if rotate else 0, color="#fff", bold=True))
    # Draw these last so neither a part outline nor a designator background can hide a stroke.
    if index_paths or window_paths:
        rows.extend([physical, *window_paths, *index_paths, "</g>"])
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
