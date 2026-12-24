"""Bind a multi-page schematic, native pad identities and a caller-supplied board."""

from collections import Counter
from hashlib import sha256
from math import ceil, floor

from .board_source import _body, _number, _um
from .contract import decode, digest, string
from .folio import _symbol, preflight
from .folio_guard import _evidence, _properties, _snapshot
from .folio_host import _lines, _segment
from .folio_wires import _graph, _terminals
from .sheet import ensure
from .workspace import files_of, fingerprint, run_folder


def _file(root, name):
    path = root / name
    ensure(path.is_file() and path.resolve(strict=True) == path and path.stat().st_nlink == 1,
           "缺失或重定向的重开证据 " + name)
    with path.open("rb") as stream:
        data = stream.read(32_000_001)
    ensure(len(data) <= 32_000_000, "重开证据过大")
    return data


def _read(root, name):
    return decode(_file(root, name + ".json").decode("utf-8-sig"))


def _records(raw):
    doc = None
    for line in raw.decode("utf-8-sig").splitlines():
        if not line.strip():
            continue
        head, sep, data = line.strip().partition("||")
        ensure(sep, "原生文档记录不完整")
        header = decode(head)
        key = header["type"]
        body = data.removesuffix("|")
        if key == "DOCHEAD":
            record = decode(body)
            doc = (record["docType"], record["uuid"])
            yield doc, key, None, record
        else:
            ensure(doc is not None, "缺少原生文档头")
            if doc[0] in ("FOOTPRINT", "PCB") or key == "META":
                yield doc, key, header["id"], decode(body) if body else None


def _board(files, schematic):
    profile = decode(files["Circuit.eprj3"].decode("utf-8-sig"))["profile"]
    ensure(all(len(profile[k]) == 1 for k in ("boards", "schematics", "pcbs")), "需要唯一板与原理图")
    board, entry = next(iter(profile["boards"].items()))
    pcb, item = next(iter(profile["pcbs"].items()))
    sch = profile["schematics"][schematic]
    string(board)
    string(pcb)
    ensure(entry["uuid"] == board == item["board"] == sch["board"] and
           sch["uuid"] == schematic and item["uuid"] == pcb, "原理图和 PCB 不在同一块板")
    copper = [raw for path, raw in files.items() if path.endswith(".epcb2")]
    ensure(len(copper) == 1, "缺少或重复 PCB 文件")
    records = list(_records(copper[0]))
    ensure([kind for _, kind, _, _ in records] == ["DOCHEAD", "META"] and
           all(doc == ("PCB", pcb) for doc, *_ in records) and records[1][3]["board"] == board,
           "PCB 已有内容或原生身份变化")
    return board, pcb


def _embedded(raw, *, schematic=True):
    result, bindings, pages = {}, {}, []
    for (kind, uid), key, ident, row in _records(raw):
        if kind in ("DEVICE", "SYMBOL") and key == "META":
            ensure((kind, uid) not in bindings, "原生库绑定重复")
            bindings[kind, uid] = row["source"].split("|")[0]
        if kind == "SCH_PAGE" and key == "DOCHEAD":
            pages.append(uid)
        if kind != "FOOTPRINT":
            continue
        if key == "DOCHEAD":
            ensure(uid not in result, "图页中封装标识重复")
            result[uid] = dict(pads={}, vias=[], boxes=[])
            continue
        fp = result[uid]
        if key == "META":
            ensure("source" not in fp, "封装来源重复")
            fp.update(source=row["source"].split("|")[0], package=row["title"])
            string(fp["source"])
            string(fp["package"])
        elif key in ("PAD", "VIA"):
            string(ident)
            if key == "PAD":
                pin = row["num"]
                string(pin)
                ensure(pin not in fp["pads"], "重复焊盘 " + pin)
                fp["pads"][pin] = dict(row, pad_id=ident)
            else:
                fp["vias"].append(dict(row, via_id=ident))
        elif key in ("POLY", "FILL") and row.get("layerId") == 48:
            _body(fp, row)
        elif key in ("SLOT", "HOLE") or (key not in ("LAYER", "ACTIVE_LAYER", "LAYER_PHYS", "PRIMITIVE")
                                         and row.get("layerId") in (1, 2, 11, 12, *range(15, 47))):
            raise ValueError("封装含未核验的铜或钻孔")
    for fp in result.values():
        ids = [p["pad_id"] for p in fp["pads"].values()] + [v["via_id"] for v in fp["vias"]]
        ensure(fp["boxes"] and fp["pads"] and len(set(ids)) == len(ids), "缺少本体、焊盘或图元身份重复")
    ensure(len(pages) == int(schematic), "原生图页归属不明")
    return pages[0] if pages else None, bindings, result


def _footprints(raw):
    """Parse the embedded footprint documents in a saved native PCB."""
    return _embedded(raw, schematic=False)[2]


def _page(root, number, job, receipt, obs, groups, defaults, parts, bindings):
    index = number-1
    owners = receipt["units"][index]
    plan = job["layout"][index]
    data = _read(root, f"read-{number:02}")
    image = _file(root, f"page-{number:02}.png")
    ensure(sha256(image).hexdigest() == obs["previews"][index] and
           _read(root, f"created-{number:02}") == owners and
           data["id"] == receipt["ids"][index] and
           data["name"] == plan["name"] == job["pages"][index]["name"] and
           data["title"] is False and data["paper"] == "Drawing-Symbol_" + plan.get("paper", "A4"),
           f"图页 {number} 的身份、图框或存档与回执不符")
    planned = {_segment(line): net for net, line, _ in _lines(plan)}
    ensure(Counter(_segment(line) for _, line in data["wires"]) == Counter(planned.keys()) and
           all(not net or net == planned[_segment(line)] for net, line in data["wires"]) and
           sorted(data["texts"]) == sorted(t[:3] for t in plan["texts"]), f"图页 {number} 重开线段或文本变化")
    # Reconstruct contact groups from the saved sheet independently of the SDK netlist.
    _graph(groups, _terminals(job, receipt, number, groups, groups))
    items = {item["id"]: item for item in data["items"]}
    ensure(len(items) == len(data["items"]) and set(items) == set(owners.values()), "图页器件身份不符")
    for ident, group in groups.items():
        if group[ident][0]["type"] == "COMPONENT" and ident not in items:
            extra = _properties(group, ident, defaults)
            ensure(not any(extra.get(k) for k in ("Designator", "Unique ID", "Footprint", "Device")),
                   "存在未列入网表的原生器件")
    for cell in plan["units"]:
        unit = cell["unit"]
        ref = unit.partition(".")[0]
        owner = owners[unit]
        group, item, part = groups[owner], items[owner], parts[ref]
        props = _properties(group, owner, defaults)
        lib = job["library"][part["code"]]
        ensure(bindings["SYMBOL", props["Symbol"]] == lib["symbol"] and
               (not props.get("Device") or bindings["DEVICE", props["Device"]] == lib["device"]),
               "封装所属器件或符号库不符 " + unit)
        ensure(group[owner][0]["type"] == "COMPONENT" and item["ref"] == cell["ref"] == ref and
               item["at"] == cell["at"] and item["native"] == group[owner][1]["partId"] and
               (not cell["native"] or item["native"] == cell["native"]) and
               props["Unique ID"] == item["uid"] == part["uid"] and props["Designator"] == ref and
               props["Supplier Part"] == cell["code"] == part["code"] and props["Convert to PCB"] == "yes" and
               item["footprint"] == part["footprint"], "原生物理身份、分部或封装不符 " + unit)
        # A secondary symbol can inherit a footprint through the physical UID.
        # Require a real binding on at least one unit and agreement on all others.
        if props.get("Footprint"):
            ensure(props.get("Device") and props["Footprint"] == part["footprint"], "原生封装不一致 " + unit)
            part["bound"] = True
        a, b = cell["anchor"]
        labels = {name: [visible, x, y, value] for name, visible, x, y, value in item["fields"]}
        ensure(len(item["fields"]) == 2 and labels["Designator"] == [True, a, b, ref] and
               labels["Name"][:3] == [True, a, b-12] and
               labels["Name"][3] in (lib["name"], "={Value}", "={Manufacturer Part}"),
               "重开标注不符 " + unit)
        for name, field in (("mpn", "Manufacturer Part"), ("manufacturer", "Manufacturer")):
            value = props[field]
            string(value)
            ensure(part.setdefault(name, value) == value, "分部制造商信息不一致 " + ref)
        pins = {p["number"]: [p["name"] or "", *p["at"], p["net"] is None] for p in cell["pins"]}
        seen = {}
        for pin, name, x, y, nc in item["pins"]:
            ensure(type(nc) is bool and nc is (dict(part["pins"])[pin] is None), "空脚不符 " + unit)
            seen[pin] = [name or "", x, y, nc]
        ensure(len(seen) == len(item["pins"]) and seen == pins, "分部引脚集合不符 " + unit)


def source(folder, expected, *, project_sha256, input_sha256=None):
    """Read an unchanged closed folio and its blank PCB. No host or model calls."""
    try:
        root = run_folder(folder)
        job, receipt, report = _evidence(root)
        obs = _read(root, "observed")
        count = len(job["pages"])
        ensure(count >= 2 and len(job["layout"]) == len(obs["previews"]) == count and
               digest(obs) == report["observed_sha256"] and job["expected"] == digest(expected) and
               (input_sha256 is None or input_sha256 == digest(job)), "多页来源、独立预期或任务版本不符")
        preflight({k: job[k] for k in ("schema", "project_id", "name", "pages", "parts", "links")}, expected)
        defaults = {}
        stamp, _, groups = _snapshot(root, job, receipt, defaults=defaults)
        ensure(stamp == report["project_sha256"] == project_sha256, "源工程摘要不符")
        files = files_of(root, pages=count)
        ensure(digest({k: sha256(v).hexdigest() for k, v in files.items()}) == stamp, "读取期间工程变化")
        board, pcb = _board(files, receipt["schematic"])
        footprints, bindings = {}, {}
        for path, raw in files.items():
            if path.endswith(".esch2"):
                page, bindings_for_page, shapes = _embedded(raw)
                bindings[page] = bindings_for_page
                for uid, shape in shapes.items():
                    ensure(footprints.setdefault(uid, shape) == shape, "同一封装跨页几何不一致")
        netlist = _read(root, "netlist")
        ensure(netlist["drc"] == obs["drc"] == [], "整图规则检查未通过")
        parts = {}
        for code, lib in job["library"].items():
            ensure(lib["code"] == code, "库料号不一致")
            _symbol(lib)
        for row in netlist["rows"]:
            ref, ident, code, uid = row["ref"], row["footprint"], row["code"], row["uid"]
            lib, shape = job["library"][code], footprints[ident]
            pins = {n: net for n, net, _ in row["pins"]}
            names = {n: name or "" for n, _, name in row["pins"]}
            ensure(ref not in parts and uid == receipt["physical"][ref] and
                   shape["source"] == lib["footprint"] and len(pins) == len(row["pins"]) == len(lib["pins"]) and
                   set(pins) == set(shape["pads"]) == set(lib["pads"]) and
                   names == {n: name or "" for n, name in lib["pins"]} and
                   dict(code=code, pins=pins) == expected["parts"][ref], "网表与独立针表、原生封装不一致 " + ref)
            parts[ref] = dict(ref=ref, code=code, uid=uid, footprint=ident, library_footprint=lib["footprint"],
                              name=lib["name"], package=shape["package"], pins=[[n, v] for n, v in pins.items()])
        ensure(parts.keys() == job["parts"].keys() and {p["footprint"] for p in parts.values()} == set(footprints),
               "整图网表或封装集合不完整")
        for number in range(1, count+1):
            _page(root, number, job, receipt, obs, groups[number], defaults[number], parts,
                  bindings[receipt["ids"][number-1]])
        ensure(all(p.pop("bound", False) for p in parts.values()), "缺少物理器件的原生封装绑定")
        ensure(fingerprint(root, pages=count) == stamp, "核对期间原工程改变")
        return dict(project_id=job["project_id"], project_sha256=stamp, source_sha256=stamp,
                    input_sha256=digest(job), expected_sha256=digest(expected), observed_sha256=digest(obs),
                    board=board, pcb=pcb, schematic=receipt["schematic"], pages=receipt["ids"],
                    parts=list(parts.values()), footprints=footprints, release_allowed=False)
    except (KeyError, TypeError, AttributeError, IndexError, StopIteration) as exc:
        raise ValueError("缺少可核对的多页原生记录、制造商、封装或焊盘") from exc


def _rotate(x, y, angle):
    ensure(_number(angle) % 90 == 0, "焊盘或槽孔角度不受支持")
    return {0: (x, y), 90: (-y, x), 180: (-x, -y), 270: (y, -x)}[angle % 360]


def _extent(points):
    return [fn(p[i] for p in points) for fn in (min, max) for i in (0, 1)]


def _place(part, x, y):
    u, v = _rotate(x, y, part["rotation"])
    return [part["at"][0]+u, part["at"][1]+v]


def _box(part, rect):
    return _extent([_place(part, *rect[:2]), _place(part, *rect[2:])])


def _envelope(part, rect):
    # Round outward before rotating the footprint, never inward at a board edge.
    return _box(part, [fn(v*25.4) for v, fn in zip(rect, (floor, floor, ceil, ceil))])


def _pad(part, pad, net):
    spec, angle = pad["defaultPad"], pad["padAngle"]
    kind = spec["padType"]
    ensure(kind in ("RECT", "ELLIPSE", "OVAL", "POLYGON") and pad["plated"] is True and
           pad["padType"] == "NORMAL" and not pad["specialPad"] and not spec.get("radius") and
           _um(pad["padOffsetX"]) == _um(pad["padOffsetY"]) == 0 and not pad["netName"] and
           _number(angle) % 90 == 0, "焊盘结构、偏移或旋转不受支持")
    x, y = _number(pad["centerX"]), _number(pad["centerY"])
    result = dict(ref=part["ref"], pin=pad["num"], at=_place(part, _um(x), _um(y)), net=net,
                  shape="circle" if kind == "ELLIPSE" else kind.lower(), drill=0, slot=None)
    if kind == "POLYGON":
        path = spec["path"]
        if type(path[0]) is list:
            ensure(len(path) == 1, "多轮廓焊盘不受支持")
            path = path[0]
        ensure(len(path) >= 9 and len(path) % 2 and path[2] == "L" and path[:2] == path[-2:],
               "多边形焊盘轮廓不完整")
        values = [_number(v) for v in path[:2]+path[3:]]
        raw = list(zip(values[::2], values[1::2]))
        rotated = [_rotate(i-x, j-y, angle) for i, j in raw]
        actual = [(x+i, y+j) for i, j in rotated]
        rect = _extent(actual)
        w, h = rect[2]-rect[0], rect[3]-rect[1]
        # Some native records retain both a path in the footprint frame and
        # an explicit angle. Bind both interpretations, without guessing.
        for key, path in (("raw_polygon", raw), ("polygon", actual)):
            result[key] = [_place(part, _um(u), _um(v)) for u, v in path]
        result["raw_bbox"] = _envelope(part, _extent(raw))
    else:
        w, h = _number(spec["width"]), _number(spec["height"])
        ensure(kind != "ELLIPSE" or w == h, "非圆椭圆焊盘不受支持")
        if angle % 180:
            w, h = h, w
        rect = [x-w/2, y-h/2, x+w/2, y+h/2]
    size = [_um(w), _um(h)]
    ensure(min(size) > 0, "焊盘尺寸无效")
    hole = pad["hole"]
    if hole is not None:
        a, b = _number(hole["width"]), _number(hole["height"])
        if hole["holeType"] == "SLOT":
            axes = _rotate(a, b, angle + _number(pad["relativeAngle"]))
            slot = [_um(abs(v)) for v in axes]
            ensure(min(a, b) > 0 and a != b and all(0 < s < p for s, p in zip(slot, size)),
                   "槽孔尺寸不符")
            result["drill"] = min(slot)
            result["slot"] = slot[::-1] if part["rotation"] % 180 else slot
        else:
            ensure(hole["holeType"] == "ROUND" and a == b and
                   (a == 0 or 0 < _um(a) < min(size)), "圆孔尺寸不符")
            result["drill"] = _um(a)
    ensure(type(pad["layerId"]) is int and pad["layerId"] == (12 if result["drill"] else 1) and
           not (kind == "POLYGON" and result["drill"]), "焊盘板层或钻孔不一致")
    result.update(size=size[::-1] if part["rotation"] % 180 else size, bbox=_envelope(part, rect))
    return result


def _via(part, via, pads):
    x, y = _place(part, _um(via["centerX"]), _um(via["centerY"]))
    hole, width = _um(via["holeDiameter"]), _um(via["viaDiameter"])
    ensure(via["viaType"] == "NORMAL" and not via["netName"] and 0 < hole < width, "不明的封装过孔")
    owners = [p["pin"] for p in pads if p["shape"] == "rect" and not p["drill"]
              and all(2*abs(u-v)+width <= n for u, v, n in zip(p["at"], (x, y), p["size"]))]
    ensure(len(owners) == 1, "不能确定内置过孔是否完整位于单个焊盘内")
    return dict(ref=part["ref"], x=x, y=y, hole=hole, diameter=width, owner=owners[0], net=None)


def check_board(origin, board):
    """Compare all board pad centers, shapes, nets, slots and embedded holes to the folio."""
    try:
        ensure(board["unit"] == "um" and all(board["inputs"][k] == origin[k] for k in
               ("project_sha256", "input_sha256", "expected_sha256")), "板级预览所属原理图或单位不符")
        placements = {p["ref"]: p for p in board["parts"]}
        seen = {(q["ref"], q["pin"]): q for q in board["pads"]}
        ensure(len(placements) == len(board["parts"]) == len(origin["parts"]) and
               len(seen) == len(board["pads"]), "板上缺件、位号或焊盘重复")
        vias, counts = [], Counter()
        for row in origin["parts"]:
            ref = row["ref"]
            part, fp = placements[ref], origin["footprints"][row["footprint"]]
            ensure(part["code"] == row["code"] and part.get("model", row["mpn"]) == row["mpn"] and
                   part.get("uid", row["uid"]) == row["uid"] and
                   part.get("footprint", row["library_footprint"]) == row["library_footprint"] and
                   part.get("footprint_name", fp["package"]) == fp["package"] and
                   part.get("side", "Top") == "Top" and type(part["rotation"]) is int and
                   part["rotation"] in (0, 90, 180, 270) and len(part["at"]) == 2 and
                   all(type(v) is int for v in part["at"]), "板级器件身份或姿态不符 " + ref)
            pads = []
            for pin, net in row["pins"]:
                pad = _pad(part, fp["pads"][pin], net)
                actual = seen.pop((ref, pin))
                ensure(digest(actual) == digest(pad), "原生焊盘几何或网络与预览不符 " + ref + "." + pin)
                pads.append(pad)
                counts[net] += 1
            if "box" in part:
                x, y, u, v = part["box"]
                extents = [_box(part, area) for area in fp["boxes"]]
                extents.extend(p[k] for p in pads for k in ("bbox", "raw_bbox") if k in p)
                ensure(all(type(i) is int for i in part["box"]) and
                       all(x <= a <= c <= u and y <= b <= d <= v for a, b, c, d in extents),
                       "器件外框未覆盖实际本体与焊盘 " + ref)
            vias.extend(_via(part, v, pads) for v in fp["vias"])
        ensure(not seen and Counter(map(digest, vias)) == Counter(map(digest, board.get("footprint_vias", []))),
               "预览多出焊盘或封装过孔不符")
        return dict(consistent=True, source_sha256=origin["project_sha256"], board_sha256=digest(board),
                    parts=len(placements), pads=sum(counts.values()), nc=counts[None],
                    nets=len(set(counts)-{None}), release_allowed=False)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("缺少原生焊盘、板级器件或几何证据") from exc
