"""Offline, review-only CAM export. The readers accept the emitted subset only."""
from collections import Counter
import csv
import io
import re

from .contract import digest


_LAYERS = {
    "top.gtl": "Copper,L1,Top", "bottom.gbl": "Copper,L2,Bot",
    "top.gts": "Soldermask,Top", "bottom.gbs": "Soldermask,Bot",
    "top.gtp": "Paste,Top", "bottom.gbp": "Paste,Bot", "outline.gko": "Profile,NP",
}
_BOM = ["Designator", "Code", "Footprint", "MPN", "Quantity", "Assembly", "Package", "Manufacturer"]
_CPL = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _mm(um):
    """Whole micrometres as explicit millimetres, including the sign at zero."""
    _require(type(um) is int and abs(um) < 10_000_000, "超出毫米 4.6 坐标范围")
    return ("-" if um < 0 else "") + f"{abs(um)//1000}.{abs(um)%1000:03}"


def _um(mm):
    _require(re.fullmatch(r"-?[0-9]{1,4}\.[0-9]{3}", mm), "毫米值无效")
    return int(mm.replace(".", ""))


def _ascii(rows):
    return ("\n".join(rows) + "\n").encode("ascii")


def _gerber(function, features):
    """Emit aperture flashes, circular strokes, and single-contour filled regions."""
    polarity = "Negative" if function.startswith("Soldermask,") else "Positive"
    rows = ["%FSLAX46Y46*%", "%MOMM*%", f"%TF.FileFunction,{function}*%",
            f"%TF.FilePolarity,{polarity}*%", "%LPD*%"]
    tools = {}
    for shape, sizes, *_ in features:
        if shape == "region":
            continue
        if (shape, sizes) not in tools:
            code = len(tools) + 10
            tools[shape, sizes] = code
            dimensions = "X".join(_mm(v) for v in sizes)
            rows.append(f"%ADD{code}{shape},{dimensions}*%")
    rows.append("G01*")
    active = None
    for shape, sizes, *coords in features:
        if shape == "region":
            rows.append("G36*")
            for i, (x, y) in enumerate(sizes):
                rows.append(f"X{x*1000}Y{y*1000}D0{1 if i else 2}*")
            rows.append("G37*")
            continue
        x, y, *end = coords
        if tools[shape, sizes] != active:
            active = tools[shape, sizes]
            rows.append(f"D{active}*")
        if end:
            rows.append(f"X{x*1000}Y{y*1000}D02*")
            rows.append(f"X{end[0]*1000}Y{end[1]*1000}D01*")
        else:
            rows.append(f"X{x*1000}Y{y*1000}D03*")
    return _ascii([*rows, "M02*"])


def _read_gerber(data, function):
    rows = data.decode("ascii").splitlines()
    polarity = "Negative" if function.startswith("Soldermask,") else "Positive"
    _require(rows[:5] == ["%FSLAX46Y46*%", "%MOMM*%", f"%TF.FileFunction,{function}*%",
                          f"%TF.FilePolarity,{polarity}*%", "%LPD*%"]
             and rows[-1] == "M02*", "层、极性、格式或结束符不符")
    tools, shapes = {}, Counter()
    current = start = region = None
    linear = False
    for line in rows[5:-1]:
        if not linear:
            if line == "G01*":
                linear = True
                continue
            m = re.fullmatch(r"%ADD([1-9][0-9]+)([CRO]),([0-9.X]+)\*%", line)
            _require(m and m[1] not in tools, "光圈定义无效或重复")
            sizes = tuple(_um(number) for number in m[3].split("X"))
            _require(len(sizes) == (1 if m[2] == "C" else 2) and min(sizes) > 0
                     and (m[2] != "O" or sizes[0] != sizes[1]),
                     "光圈尺寸无效")
            tools[m[1]] = (m[2], sizes)
            continue
        if line == "G36*":
            _require(region is None and start is None, "填充区嵌套或打断描线")
            region = []
            continue
        if line == "G37*":
            _require(region and len(region) >= 4 and region[-1] == region[0]
                     and len(set(region)) == len(region)-1, "填充区开口或重复顶点")
            shapes[("region", tuple(region))] += 1
            region = None
            continue
        select = re.fullmatch(r"D([1-9][0-9]+)\*", line)
        if select:
            _require(select[1] in tools and start is None and region is None, "光圈选择无效")
            current = tools[select[1]]
            continue
        m = re.fullmatch(r"X(-?[0-9]{1,10})Y(-?[0-9]{1,10})D0([123])\*", line)
        _require(m, "光绘指令不符")
        raw = (int(m[1]), int(m[2]))
        _require(all(v % 1000 == 0 for v in raw), "坐标超出微米栅格")
        point = tuple(v // 1000 for v in raw)
        if region is not None:
            _require(m[3] == ("1" if region else "2"), "填充区必须为单一连续轮廓")
            region.append(point)
            continue
        _require(current and (m[3] == "1") == (start is not None), "光绘指令不符")
        if m[3] == "2":
            start = point
        else:
            shapes[(*current, *(start or ()), *point)] += 1
            start = None
    _require(linear and start is None and region is None, "图层、线段或填充区截断")
    return shapes


def _drill(holes):
    """One plated hit per physical hole; explicit decimal coordinates avoid zero suppression."""
    groups = {}
    for x, y, d in holes:
        groups.setdefault(d, []).append((x, y))
    _require(1 <= len(groups) <= 99, "金属化孔刀具数量无效")
    header, body = ["M48", ";TYPE=PLATED", "METRIC"], ["%", "G90", "G05"]
    for code, diameter in enumerate(sorted(groups), 1):
        header.append(f"T{code:02}C{_mm(diameter)}")
        body.append(f"T{code:02}")
        body.extend(f"X{_mm(x)}Y{_mm(y)}" for x, y in sorted(groups[diameter]))
    return _ascii([*header, *body, "M30"])


def _read_drill(data):
    rows = data.decode("ascii").splitlines()
    _require(rows[:3] == ["M48", ";TYPE=PLATED", "METRIC"] and rows[-1] == "M30",
             "钻孔单位、类型或结束符不符")
    i = rows.index("%")
    _require(rows[i+1:i+3] == ["G90", "G05"], "钻孔模式无效")
    tools, hits = {}, Counter()
    for line in rows[3:i]:
        m = re.fullmatch(r"T([0-9]{2})C([0-9.]+)", line)
        _require(m and m[1] != "00" and m[1] not in tools, "钻孔刀具无效或重复")
        tools[m[1]] = _um(m[2])
    tool = None
    for line in rows[i+3:-1]:
        if line.startswith("T"):
            _require(line[1:] in tools, "未知钻孔刀具")
            tool = tools[line[1:]]
            continue
        m = re.fullmatch(r"X(-?[0-9.]+)Y(-?[0-9.]+)", line)
        _require(m and tool, "钻孔指令无效")
        hits[(_um(m[1]), _um(m[2]), tool)] += 1
    return hits


def _csv(columns, records):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(columns)
    writer.writerows(records)
    return output.getvalue().encode("utf-8-sig")


def _read_csv(data, columns):
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    _require(next(rows, None) == columns, "表头不符")
    entries = {}
    for row in rows:
        _require(len(row) == len(columns) and row[0] and row[0] not in entries, "列数或位号无效")
        entries[row[0]] = row[1:]
    return entries


def _validate(board):
    _require(type(board) is dict and board.get("unit") == "um", "输入须以微米为单位")
    _require(board.get("status", "review_required") == "review_required"
             and board.get("release_allowed", False) is False, "板级状态不允许审图导出")
    for key in ("parts", "pads", "lines", "vias"):
        _require(type(board.get(key)) is list, "缺少板级数据 " + key)

    def dimensions(values):
        _require(type(values) is list and len(values) == 2 and all(
            type(a) is int and 0 < a < 10_000_000 for a in values), "尺寸必须为正整数微米")
        return values

    bounds, rules = board.get("board"), board.get("rules")
    _require(type(bounds) is list and len(bounds) == 4 and all(
        type(v) is int and v == 0 for v in bounds[:2]), "需要原点为零的矩形板框")
    width, height = dimensions(bounds[2:])
    _require(type(rules) is dict and type(rules.get("mask")) is int
             and rules["mask"] >= 0, "阻焊单边扩窗须为非负整数微米")
    expansion = 2 * rules["mask"]

    def inside(point, w=0, h=0):
        _require(type(point) is list and len(point) == 2 and all(
            type(a) is int and size <= 2*a <= 2*limit-size
            for a, size, limit in zip(point, (w, h), (width, height))), "坐标无效或图元超出板框")

    parts, pins, holes, nets = {}, set(), set(), set()
    for part in board["parts"]:
        _require(type(part) is dict, "物料格式无效")
        for key in ("ref", "code", "footprint", "mpn", "package", "manufacturer"):
            if key in ("package", "manufacturer") and part.get(key, "") == "":
                continue
            text = part.get(key)
            _require(type(text) is str and text.strip() and text.isprintable()
                     and len(text) <= 1000 and text.lstrip()[0] not in "=+-@",
                     "物料文本或表格字段无效 " + key)
        ref = part["ref"]
        _require(ref not in parts and part.get("assembly") in ("smd", "pth"), "位号重复或装配类型不明")
        _require(type(part.get("rotation")) is int and part["rotation"] in (0, 90, 180, 270),
                 "装配角度须为逆时针直角方向 " + ref)
        side = part.get("side", "Top")
        _require(side in ("Top", "Bottom") and (side == "Top" or part["assembly"] == "smd"),
                 "装配面无效或通孔器件未顶装 " + ref)
        layer = part.get("layer", side)
        _require(layer == side or (type(layer) is int and layer == (1 if side == "Top" else 2)),
                 "装配面与板层冲突 " + ref)
        inside(part.get("at"))
        parts[ref] = part["assembly"]

    def hole(point, diameter, drill):
        _require(type(drill) is int and 0 < drill < diameter and tuple(point) not in holes,
                 "孔径、孔环或重复孔位错误")
        holes.add(tuple(point))

    outlines = {}
    for pad in board["pads"]:
        _require(type(pad) is dict and type(pad.get("ref")) is str and pad["ref"] in parts
                 and type(pad.get("pin")) is str and pad["pin"].strip(), "焊盘位号或引脚无效")
        key = (pad["ref"], pad["pin"])
        _require(key not in pins, "重复引脚")
        pins.add(key)
        _require("net" in pad and (pad["net"] is None or type(pad["net"]) is str
                                 and pad["net"].strip()), "焊盘网络无效")
        if pad["net"] is not None:
            nets.add(pad["net"])
        w, h = dimensions(pad.get("size"))
        _require("side" not in pad, "焊盘板面由器件决定")
        pth = parts[key[0]] == "pth"
        shape = pad.get("shape", "circle" if pth else "rect")
        if shape == "polygon":
            from .pad_polygon import bounds as polygon_bounds
            _require(not pth, "多边形焊盘仅支持贴片")
            box = outlines[key] = polygon_bounds(pad)
            inside(box[:2], expansion, expansion)
            inside(box[2:], expansion, expansion)
            continue
        _require("polygon" not in pad, "普通焊盘不得附加多边形")
        inside(pad.get("at"), w+expansion, h+expansion)
        _require(shape == "rect" or (shape == "circle" and w == h)
                 or (shape == "oval" and w != h), "焊盘形状或尺寸无效")
        if pth:
            hole(pad["at"], min(w, h), pad.get("drill"))
        else:
            _require(type(pad.get("drill")) is int and not pad["drill"], "贴片盘不得钻孔")
    _require(parts and set(parts) == {ref for ref, pin in pins}, "位号与焊盘集合不符")
    for line in board["lines"]:
        _require(type(line) is list and len(line) == 7, "线段格式无效")
        net, layer, size, x, y, u, v = line
        _require(type(net) is str and net in nets and type(layer) is int and layer in (1, 2)
                 and type(size) is int and size > 0 and (x, y) != (u, v), "网络、线宽、层或端点错误")
        inside([x, y], size, size)
        inside([u, v], size, size)
    for via in board["vias"]:
        _require(type(via) is list and len(via) == 5, "过孔格式无效")
        net, x, y, diameter, drill = via
        _require(type(net) is str and net in nets and type(diameter) is int, "过孔网络或尺寸无效")
        inside([x, y], diameter, diameter)
        hole([x, y], diameter, drill)
    if "routing_review" in board or "pairs" in rules or "plane" in rules:
        from .board_plan import check_routed_copper
        try:
            check_routed_copper(board, outlines)
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ValueError("差分或参考铜规则不完整") from exc
    return outlines


def export_cam(board):
    """Render a reviewed two-layer layout as an in-memory file set."""
    _validate(board)
    layers = {name: [] for name in _LAYERS}
    holes = []
    expansion = 2 * board["rules"]["mask"]
    mounting = {p["ref"]: p.get("side", "Top") for p in board["parts"]}
    faces = {"Top": ("top.gtl", "top.gts", "top.gtp"),
             "Bottom": ("bottom.gbl", "bottom.gbs", "bottom.gbp")}
    for pad in board["pads"]:
        x, y = pad["at"]
        w, h = pad["size"]
        # Both faces use board coordinates. Rotation and reflection were applied at placement.
        shape = pad.get("shape", "circle" if pad["drill"] else "rect")
        if shape == "polygon":
            copper, mask, paste = faces[mounting[pad["ref"]]]
            points = tuple(map(tuple, pad["polygon"]))
            for name in (copper, mask, paste):
                layers[name].append(("region", points))
            # The union of the original area and round perimeter strokes is its disk dilation.
            if expansion:
                layers[mask].extend(("C", (expansion,), *a, *b)
                                    for a, b in zip(points, points[1:]))
            continue
        aperture = {"circle": "C", "rect": "R", "oval": "O"}[shape]
        dims = (w,) if aperture == "C" else (w, h)
        item = (aperture, dims, x, y)
        opening = (aperture, tuple(v+expansion for v in dims), x, y)
        if pad["drill"]:
            targets = faces.values()
            holes.append((x, y, pad["drill"]))
        else:
            targets = [faces[mounting[pad["ref"]]]]
        for copper, mask, paste in targets:
            layers[copper].append(item)
            layers[mask].append(opening)
            if not pad["drill"]:
                layers[paste].append(item)
    for _, x, y, diameter, drill in board["vias"]:
        for name in ("top.gtl", "bottom.gbl"):
            layers[name].append(("C", (diameter,), x, y))
        holes.append((x, y, drill))
    for _, side, width, x, y, u, v in board["lines"]:
        layers["top.gtl" if side == 1 else "bottom.gbl"].append(("C", (width,), x, y, u, v))

    # The profile stroke centre defines the finished board edge, without cutter compensation.
    _, _, w, h = board["board"]
    corners = [(0, 0), (w, 0), (w, h), (0, h), (0, 0)]
    layers["outline.gko"] = [("C", (100,), *a, *b) for a, b in zip(corners, corners[1:])]
    files = {name: _gerber(_LAYERS[name], features) for name, features in layers.items()
             if features or not _LAYERS[name].startswith("Paste,")}
    if holes:
        files["plated.drl"] = _drill(holes)
    parts = sorted(board["parts"], key=lambda p: p["ref"])
    files["bom.csv"] = _csv(_BOM, (
        [p["ref"], p["code"], p["footprint"], p["mpn"], 1, p["assembly"],
         p.get("package", ""), p.get("manufacturer", "")] for p in parts))
    files["cpl.csv"] = _csv(_CPL, (
        [p["ref"], *map(_mm, p["at"]), mounting[p["ref"]], p["rotation"]]
        for p in parts if p["assembly"] == "smd"))
    return files


def _expected_layer(board, name):
    """Count physical objects for ONE layer directly from the source, independently of export."""
    if name == "outline.gko":
        _, _, w, h = board["board"]
        return Counter(("C", (100,), *edge) for edge in (
            (0, 0, w, 0), (w, 0, w, h), (w, h, 0, h), (0, h, 0, 0)))
    side = 2 if name.startswith("bottom.") else 1
    mask = name.endswith((".gts", ".gbs"))
    paste = name.endswith((".gtp", ".gbp"))
    face = "Top" if side == 1 else "Bottom"
    refs = {p["ref"] for p in board["parts"] if p.get("side", "Top") == face}
    expected = Counter()
    for pad in board["pads"]:
        drilled = pad["drill"] > 0
        if (not drilled and pad["ref"] not in refs) or (paste and drilled):
            continue
        shape = pad.get("shape", "circle" if drilled else "rect")
        if shape == "polygon":
            contour = tuple((x, y) for x, y in pad["polygon"])
            expected[("region", contour)] += 1
            if mask and board["rules"]["mask"]:
                diameter = 2 * board["rules"]["mask"]
                for i in range(1, len(contour)):
                    expected[("C", (diameter,), *contour[i-1], *contour[i])] += 1
            continue
        dims = pad["size"][:1] if shape == "circle" else pad["size"]
        sizes = tuple(d + 2 * board["rules"]["mask"] if mask else d for d in dims)
        code = "C" if shape == "circle" else "O" if shape == "oval" else "R"
        expected[(code, sizes, *pad["at"])] += 1
    if not (paste or mask):
        expected.update(("C", (v[3],), v[1], v[2]) for v in board["vias"])
        expected.update(("C", (track[2],), *track[3:]) for track in board["lines"]
                        if track[1] == side)
    return expected


def _check_counts(actual, expected):
    if actual != expected:
        missing = next(iter(expected - actual), None)
        extra = next(iter(actual - expected), None)
        if missing and extra and missing[0] == extra[0] == "region":
            a, b = missing[1], extra[1]
            for i, (p, q) in enumerate(zip(a, b), 1):
                if p != q:
                    raise ValueError(f"填充区第 {i} 点不符，预期 {p}，实际 {q}")
        if missing and missing[0] == "region":
            raise ValueError(f"缺少起点为 {missing[1][0]} 的 {len(missing[1])-1} 边填充区")
        if extra and extra[0] == "region":
            raise ValueError(f"多出起点为 {extra[1][0]} 的 {len(extra[1])-1} 边填充区")
        raise ValueError(f"缺少 {missing}，多出 {extra}")


def _check_table(data, board, bom):
    observed = _read_csv(data, _BOM if bom else _CPL)
    parts = {p["ref"]: p for p in board["parts"] if bom or p["assembly"] == "smd"}
    _require(parts.keys() == observed.keys(), "位号不符 " + str(sorted(parts.keys() ^ observed.keys())))
    for ref, row in observed.items():
        part = parts[ref]
        if bom:
            _require(row == [part["code"], part["footprint"], part["mpn"], "1", part["assembly"],
                             part.get("package", ""), part.get("manufacturer", "")],
                     "物料、数量或装配方式不符 " + ref)
        else:
            x, y, layer, angle = row
            _require([_um(x), _um(y)] == part["at"] and layer == part.get("side", "Top")
                     and angle == str(part["rotation"]),
                     "装配坐标、板面或旋转不符 " + ref)
    return len(observed)


def verify_cam(board, files):
    """Read bytes from the caller, compare physical counts and origins, never grant release."""
    _validate(board)
    _require(type(files) is dict and all(type(k) is str and type(v) is bytes
                                         for k, v in files.items()), "需要文件名字节映射")
    holes = Counter((*pad["at"], pad["drill"]) for pad in board["pads"] if pad["drill"])
    holes.update((v[1], v[2], v[4]) for v in board["vias"])
    names = {*_LAYERS, "bom.csv", "cpl.csv"}
    if holes:
        names.add("plated.drl")
    mounted = {p.get("side", "Top") for p in board["parts"] if p["assembly"] == "smd"}
    for side, paste in (("Top", "top.gtp"), ("Bottom", "bottom.gbp")):
        if side not in mounted:
            names.remove(paste)
    _require(names == files.keys(), "文件清单不符 " + str(sorted(names ^ files.keys())))
    counts = {}
    for name in sorted(files):
        data = files[name]
        try:
            if name.endswith(".csv"):
                counts[name] = _check_table(data, board, name == "bom.csv")
            elif name == "plated.drl":
                _check_counts(_read_drill(data), holes)
                counts[name] = holes.total()
            else:
                actual = _read_gerber(data, _LAYERS[name])
                _check_counts(actual, _expected_layer(board, name))
                counts[name] = actual.total()
        except (ValueError, csv.Error) as exc:
            raise ValueError(f"{name} {exc}") from exc
    return dict(mode="offline", status="review_required", consistent=True, release_allowed=False,
                board_sha256=digest(board), counts=counts, holes=holes.total(),
                parts=counts["bom.csv"], placements=counts["cpl.csv"])
