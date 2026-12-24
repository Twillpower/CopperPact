"""Read-only admission of initial single-page jobs saved before step receipts existed.

The caller binds the approved job, route order and complete file fingerprint.
No degree of geometric similarity can substitute for those bindings.
"""
from collections import Counter, defaultdict
from itertools import pairwise
import re

from .contract import decode, string
from .native_locks import lock_report
from .pageguard import page_groups
from .placement import attributes, pins_at, validate
from .routing import preview_routes
from .sheet import design_check, ensure, position
from .workspace import files_of


def _records(raw):
    for line in raw.decode("utf-8-sig").split("\n"):
        if line.strip():
            head, sep, body = line.strip().removesuffix("|").partition("||")
            ensure(sep, "原生文档记录不完整")
            yield decode(head), body


def _single(table):
    ensure(type(table) is dict and len(table) == 1, "需要唯一的原生单页工程对象")
    uid, item = next(iter(table.items()))
    string(uid)
    ensure(uid == item["uuid"], "工程目录身份冲突")
    return uid, item


def _index(files, job):
    index = decode(files["Circuit.eprj3"].decode("utf-8-sig"))
    profile = index["profile"]
    board, bd = _single(profile["boards"])
    schematic, sch = _single(profile["schematics"])
    page, row = _single(profile["sheets"])
    titles = job["page"]["titles"]
    ensure(index["format"] == "folder" and index["name"] == job["project_id"]
           and bd["title"] == titles["board"] and sch["board"] == board
           and row["schematic_uuid"] == schematic and row["zIndex"] == 1
           and sch["name"] in ("Schematic1", titles["sheet"]), "原工程、板或图页归属不符")
    stem = "sch/" + sch["name"] + "/"
    raw = files[stem + row["title"] + ".esch2"]
    # A fresh single-sheet drawing still has the editor's empty board and panel.
    pcb, pcb_row = _single(profile["pcbs"])
    panel, panel_row = _single(profile["panels"])
    tables = {"boards", "schematics", "sheets", "panels", "pcbs"}
    ensure(len(files) == 5 and pcb_row["board"] == board
           and not any(value for k, value in profile.items() if k not in tables),
           "工程含意外文件或其他板")
    for kind, uid, name, path in (
        ("SCH", schematic, sch["name"], stem + sch["name"] + ".ecfg"),
        ("PANEL", panel, panel_row["title"], "panel/" + panel_row["title"] + ".epan2"),
        ("PCB", pcb, pcb_row["title"], "pcb/" + pcb_row["title"] + ".epcb2"),
    ):
        (h, first), (m, second) = _records(files[path])
        doc, meta = decode(first), decode(second)
        ensure(h["type"] == "DOCHEAD" and doc["docType"] == kind and doc["uuid"] == uid
               and m["type"] == "META" and meta["title"] == name
               and (kind == "PANEL" or meta["board"] == board), "工程目录与原生文件不符")
    groups = page_groups(raw, page)
    meta = groups["META"]["META"][1]
    ensure(meta["title"] == row["title"] and meta["zIndex"] == 1
           and meta["schematic"] == schematic, "原生图页元数据变化")
    return raw, page, groups, sch["name"] == titles["sheet"], index["default_sheet"]


def _libraries(raw, page):
    """Resolve local UUIDs inside this page only. Ignore retired embedded library data."""
    docs, pages = {}, []
    kind = None
    for head, body in _records(raw):
        record = head["type"]
        if record == "DOCHEAD":
            doc = decode(body)
            kind, uid = doc["docType"], doc["uuid"]
            if kind == "SCH_PAGE":
                pages.append(uid)
            elif kind in ("DEVICE", "SYMBOL", "FOOTPRINT"):
                ensure((kind, uid) not in docs, "原生库身份重复")
                records = docs[kind, uid] = defaultdict(dict)
            else:
                ensure(kind == "BLOB", "意外的原生文档")
        elif kind == "SCH_PAGE":
            ensure(body, "存在已删除的原理图记录")
        elif not kind:
            raise ValueError("缺少原生文档头")
        elif kind != "BLOB" and body and record in ("META", "PART", "PIN", "PAD", "ATTR"):
            key = head["id"]
            ensure(key not in records[record], "原生库记录身份重复")
            records[record][key] = decode(body)
    ensure(pages == [page], "缺少匹配的单张图页")
    return docs


def _source(meta):
    source, sep, library = meta["source"].partition("|")
    ensure(sep and all(re.fullmatch("[a-f0-9]{32}", s) for s in (source, library)), "原生库来源不明")
    return source


def _device(docs, body, attrs):
    uid = attrs["Device"]["value"]
    device = docs["DEVICE", uid]["META"]["META"]
    symbol = attrs["Symbol"]["value"]
    ensure(symbol == device["attributes"]["Symbol"], "器件符号归属变化")
    sym = docs["SYMBOL", symbol]
    ensure(list(sym["PART"]) == [body["partId"]], "符号分部不唯一或已更换")
    if sym["META"]["META"]["docType"] != 20:
        overrides = body.get("attrs", {})
        ensure(not any(overrides.get(k) for k in ("pinClass", "differentialPairClass", "DeviceName",
                                                   "FootprintName", "SymbolName"))
               and all(overrides.get(k,"[]") == "[]" for k in ("Devices","Footprints","Symbols")),
               "器件有额外的库映射")
    return device, sym


def _pins(symbol, part, shape):
    # PART.BBOX uses the opposite vertical axis from the measured body box.
    # PIN records already use the scene coordinates supplied by the library.
    bbox, = symbol["PART"].values()
    l, b, r, t = bbox["BBOX"]
    ensure([l, -t, r, -b] == shape["body"], "符号本体边界变化")
    pin_attrs = defaultdict(dict)
    for attr in symbol["ATTR"].values():
        key = attr["key"]
        if key in ("Pin Number", "Pin Name"):
            parent = attr["parentId"]
            ensure(parent in symbol["PIN"] and key not in pin_attrs[parent], "符号脚号或脚名归属不明")
            pin_attrs[parent][key] = attr["value"]
    ordered = {}
    roles = part["binding"]["roles"]
    for uid, pin in symbol["PIN"].items():
        attrs = pin_attrs[uid]
        number = attrs["Pin Number"]
        ensure(number not in ordered and pin["partId"] in symbol["PART"]
               and pin["display"] is True and pin["yAxisDirection"] == "up", "重复或隐藏的引脚")
        side = {0:"left", 90:"bottom", 180:"right", 270:"top"}[pin["rotation"]]
        ordered[number] = attrs["Pin Name"], [pin["x"], pin["y"], side], uid
    ensure(len(ordered) == len(roles) == len(part["pins"]), "符号引脚数量不符")
    ids = []
    for i, role in enumerate(roles):
        name, point, uid = ordered[str(i+1)]
        ensure(name == role and point == shape["pins"][i], "原生符号脚名、脚号或端点不符")
        ids.append(uid)
    return ids


def _component(part, owner, body, attrs, nc, device, sym, docs, shape, right):
    ref, binding = part["ref"], part["binding"]
    ensure([body["x"], body["y"]] == part["at"] and body["rotation"] == part["rotation"]
           and body["isMirror"] is part.get("mirror", False), "器件位置或朝向变化 " + ref)
    props = device["attributes"]
    footprint = docs["FOOTPRINT", props["Footprint"]]
    ensure(_source(device) == binding["device"] and device["title"] == binding["name"]
           and props["Supplier Part"] == part["code"] and _source(footprint["META"]["META"]) == binding["footprint"]
           and sym["META"]["META"]["docType"] == 2, "器件、商城号或封装身份变化 " + ref)
    _source(sym["META"]["META"])
    for kind, doc in (("Symbol", sym), ("Footprint", footprint)):
        link = decode(props[kind+"Name"])
        ensure(link["uuid"] == props[kind] and link["name"] == doc["META"]["META"]["title"],
               "封装或符号引用变化 " + ref)
    ensure(sorted(pad["num"] for pad in footprint["PAD"].values()) ==
           sorted(str(i+1) for i in range(len(part["pins"]))), "焊盘编号变化 " + ref)
    for key, field in attrs.items():
        if key not in ("Device", "Designator", "Unique ID"):
            default = props.get(key)
            # Some libraries persist an evaluated display name as a literal.
            if key == "Name" and field.get("value") is not None and field["value"] != default:
                link = re.fullmatch(r"=\{([^{}\r\n]+)\}", default)
                ensure(link and field["value"] == props[link[1]], "器件显示值变化 " + ref)
            else:
                ensure(field.get("value") is None or field["value"] == default, "器件属性被覆盖 " + ref)
        if key not in ("Name", "Designator"):
            ensure(not field.get("keyVisible") and not field.get("valueVisible"), "多余可见属性 " + ref)
    for key, (x, y) in zip(("Designator", "Name"), attributes(part, shape)):
        label = attrs[key]
        ensure(label["keyVisible"] is False and label["valueVisible"] is True and label["rotation"] == 0
               and label["x"] == right.get(ref, x) and label["y"] == y
               and (label["align"] == "RIGHT_BOTTOM" if ref in right else label["align"] in (None, "LEFT_BOTTOM")),
               "位号或器件名称的锚点不符 " + ref)
    ids = _pins(sym, part, shape)
    wanted = {owner + "-" + key:pt[:2] for key, pt, net in zip(ids, pins_at(part, shape), part["pins"])
              if net is None}
    ensure(nc == wanted, "不连接脚不符 " + ref)
    uid = attrs["Unique ID"]["value"]
    string(uid)
    return uid


def _layers(job):
    page = job["page"]
    frames, texts = [], [(35, 790, job["name"]), (945, 790, "原理图审查  /  禁止上电")]
    for item in page["frames"]:
        x, y, w, h = item["box"]
        frames.append((x, y, x+w, y-h))
        texts.append((x+12, y-17, item["title"]))
    for item in page.get("panels", []):
        x, y, w, h = item["box"]
        frames.append((x, y, x+w, y-h))
        texts.extend((a, b, text) for a,b,text,_ in item["texts"])
    if page.get("index"):
        texts.extend([(40,153,"跨区信号"), (165,153,"分区    位号.脚号")])
        for i, (net, refs) in enumerate(page["index"]):
            texts.extend([(40,130-16*i,net), (165,130-16*i,refs)])
    return Counter(frames), Counter(texts)


def _attrs(owner, group):
    attrs, nc = {}, {}
    for header, item in group.values():
        if header["id"] == owner:
            continue
        ensure(header["type"] == "ATTR", "意外的器件从属图元")
        key, parent = item["key"], item["parentId"]
        if key == "NO_CONNECT":
            ensure(parent not in nc and item["value"] == "yes" and item["valueVisible"] is True,
                   "引脚不连接标记异常")
            nc[parent] = [item["x"], item["y"]]
        else:
            ensure(parent == owner and key not in attrs, "器件属性归属冲突或重复")
            attrs[key] = item
    return attrs, nc


def _flag(body, attrs, device, sym):
    name = attrs["Global Net Name"]["value"]
    ensure(attrs["Name"]["value"] == name and attrs["Global Net Name"]["valueVisible"] is False
           and body["rotation"] == 0 and body["isMirror"] is False
           and sym["META"]["META"]["title"] == device["title"], "电源标识名称或位置异常")
    pin, = sym["PIN"].values()
    ensure(pin["x"] == pin["y"] == 0 and pin["display"] is True, "电源标识端点不符")
    kind = {90:"Power", 270:"AnalogGround"}[pin["rotation"]]
    ensure(attrs["Name"]["valueVisible"] is (kind == "Power"), "电源标识显示方式变化")
    ensure(all(not item.get("keyVisible") and (key == "Name" or not item.get("valueVisible")
               or key == "Designator" and item["value"] is None) for key,item in attrs.items()),
           "电源标识带有额外可见属性")
    return body["x"], body["y"], name, kind


def _edge(a,b):
    return tuple(sorted((tuple(a),tuple(b))))


def _wire(owner, group):
    edges, label = [], None
    for h, item in group.values():
        if h["id"] == owner:
            continue
        if h["type"] == "LINE":
            ensure(item["lineGroup"] == owner, "线段归属变化")
            edges.append(_edge((item["startX"],item["startY"]), (item["endX"],item["endY"])))
        else:
            ensure(h["type"] == "ATTR" and item["key"] == "NET" and item["parentId"] == owner
                   and item["keyVisible"] is False and item["valueVisible"] is True
                   and label is None, "多余、隐藏或失去归属的网标")
            label = (item["x"], item["y"], item["rotation"], item["value"])
    return tuple(sorted(edges)), label


def _planned(route):
    edges = []
    for path in [route["line"], *route.get("branches", [])]:
        points = zip(path[::2], path[1::2])
        edges.extend(_edge(a,b) for a,b in pairwise(points))
    label = (*route["label"],route["net"]) if route["label"] else None
    return tuple(sorted(edges)), label


def _check(folder, job, index):
    from .drawing import right_edges

    page = job["page"]
    parts = list(job["parts"].values())
    ensure(job["schema"] == "copperpact.drawing.v2" and page.get("style") == "functional.v3"
           and not page.get("modular") and page.get("titles") and page.get("frames")
           and 0 < len(parts) == len(job["oracle"]) <= 64 and not design_check(job),
           "只支持带独立逐脚依据和分区标题的单页新图")
    for p in parts:
        position(p["at"])
        ensure(type(p["rotation"]) is int and p["rotation"] in (0,90,180,270)
               and type(p.get("mirror", False)) is bool, "预览方向无效")
        validate(page["shapes"][p["code"]], len(p["pins"]))
    raw, sheet, groups, titled, default = _index(files_of(folder), job)
    ensure(not lock_report(groups)["locked"], "图页含有锁定的图元")
    docs = _libraries(raw, sheet)
    routes = preview_routes(job)
    alignment = right_edges(job)
    total = 1 + len(parts) + len(routes) + int(bool(alignment) or not routes)
    ids, unique = {}, set()
    frames, texts = Counter(), Counter()
    placed, wires, flags = {}, {}, {}
    table = False
    by_ref = {p["ref"]: p for p in parts}
    for owner, group in groups.items():
        h, item = group[owner]
        kind = h["type"]
        ensure(all(d.get("yAxisDirection","up") == "up" for _,d in group.values()), "坐标轴变化")
        if kind == "COMPONENT":
            attrs, nc = _attrs(owner, group)
            device, sym = _device(docs, item, attrs)
            role = sym["META"]["META"]["docType"]
            if role == 20:
                ensure(not table and attrs["Device"]["value"] == default and not nc and not sym["PIN"]
                       and item["x"] == item["y"] == item["rotation"] == 0
                       and item["isMirror"] is False, "原图框数量或位置变化")
                table = True
            elif role == 18:
                z = item["zIndex"]
                ensure(not nc and type(z) is int and z not in flags, "电源标识连接或层次异常")
                flags[z] = _flag(item, attrs, device, sym)
            else:
                ref = attrs["Designator"]["value"]
                ensure(ref in by_ref and ref not in ids, "位号重复或超出清单")
                part = by_ref[ref]
                uid = _component(part, owner, item, attrs, nc, device, sym, docs,
                                 page["shapes"][part["code"]], alignment if titled else {})
                ensure(uid not in unique, "器件唯一标识重复")
                unique.add(uid)
                ids[ref] = owner
                placed[ref] = item["zIndex"]
        elif kind == "WIRE":
            z = item["zIndex"]
            ensure(type(z) is int and z not in wires, "线组层次重复或不完整")
            wires[z] = _wire(owner, group)
        elif kind == "TEXT":
            ensure(len(group)==1 and item["rotation"]==0 and item["align"]=="LEFT_BOTTOM",
                   "图纸文字方向或归属变化")
            texts[item["x"],item["y"],item["value"]] += 1
        elif kind == "RECT":
            ensure(len(group)==1 and item["rotation"]==0, "分区边框变化")
            frames[item["dotX1"],item["dotY1"],item["dotX2"],item["dotY2"]] += 1
        else:
            ensure(kind == owner == "META" and len(group)==1, "图页含意外对象")
    ensure(table and (frames,texts) == _layers(job), "图框、功能分区或图纸说明不符")
    # Native z-order survives a save even if the storage record order changes.
    # It also binds part order when the job digest sorts dictionary keys.
    ensure(all(type(z) is int for z in placed.values()) and len(set(placed.values())) == len(ids)
           and sorted(placed,key=placed.get) == [p["ref"] for p in parts[:len(ids)]],
           "已放置器件与绘制次序不一致")
    count = len(wires)
    ensure(not count or len(parts) == len(ids) and min(wires) > max(placed.values()),
           "器件未放完就已连线")
    selected = routes[:count]
    ensure([wires[z] for z in sorted(wires)] == [_planned(r) for r in selected],
           "导线、分支或网标与计划不符")
    ensure(flags == {z+1:(*r["line"][-2:],r["net"],r["flag"])
                     for z,r in zip(sorted(wires), selected) if r["flag"]} and not flags.keys() & wires.keys(),
           "电源标识与端点不符")
    steps = 1 + len(ids) + count + int(titled and (bool(alignment) or not routes))
    ensure((steps == total) == titled and (index is None or index == steps), "保存图与步骤序号不符")
    return steps, dict(page=sheet, ids=ids)


def _checked(folder, job, index):
    try:
        return _check(folder, job, index)
    except (KeyError, AttributeError, IndexError, TypeError, RecursionError, OverflowError) as exc:
        raise ValueError("原生工程、库引用或绘制计划不完整") from exc


def infer(folder, job):
    """Infer a unique saved step only after checking the entire native prefix."""
    return _checked(folder, job, None)[0]


def prove(folder, job, index):
    """Recover IDs only from this checked sheet, never from a previous editor."""
    ensure(type(index) is int and index > 0, "已保存的步骤序号无效")
    return _checked(folder, job, index)[1]
