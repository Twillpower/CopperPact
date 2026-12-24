"""Explicit reviewed multi-sheet placement and routing, independent of the single-sheet planner."""
from collections import defaultdict
from copy import deepcopy
from itertools import combinations
import json

from . import board_native as native
from . import folio_source, pcb_rules
from .contract import digest
from .drawing import store
from .library import EdaError, require
from .workspace import files_of, fingerprint, restore, run_folder


def _geometry(board, alternate=False):
    """Keep each offset pad's two possible bounds separate. Do not invent copper between them."""
    cfg = board["rules"]
    via = cfg["bridge"]
    outer, bore, ring = via["diameter"], via["drill"], via["ring"]
    space = cfg["clearance"]
    separation = max(space, via["clearance"])
    annulus = separation + (outer-bore+1)//2
    minimums = dict(width=cfg["width"], clearance=space, edge=cfg["edge"], smd_size=1,
                    smd_gap=space, via_drill=bore, via_ring=ring, pth_drill=1, pth_ring=ring,
                    via_track=annulus, pth_track=space, via_pad=annulus, via_gap=outer-bore+separation,
                    hole_gap=space, npth_drill=1, npth_gap=space, isolation=space)
    pads, lines, vias = [], [], []
    for p in board["pads"]:
        box = p.get("raw_bbox", p["bbox"]) if alternate else p["bbox"]
        name = p["ref"]+"."+p["pin"]
        if p.get("slot"):
            x, y = p["at"]
            w, h = p["slot"]
            require(min(w, h) == p["drill"] and
                    pcb_rules._margin([x-w/2, y-h/2, x+w/2, y+h/2], box) >= ring, "槽孔环宽 " + name)
        pads.append(dict(id=name, net=p["net"], layer="*" if p["drill"] else "1",
                         domain="board", drill=p["drill"], box=box))
    nets = dict.fromkeys((p["net"] for p in pads if p["net"] is not None), "board")
    for i, (n, side, width, x, y, u, v) in enumerate(board["lines"]):
        require(n in nets and type(side) is int and side in (1, 2), "未知网络或层")
        lines.append(dict(id=f"L{i}", net=n, layer=str(side), width=width, start=[x, y], end=[u, v]))
    for i, (n, x, y, d, drill) in enumerate(board["vias"]):
        require(n in nets and [d, drill] == [outer, bore], "过孔尺寸或网络不符")
        vias.append(dict(id=f"V{i}", net=n, center=[x, y], diameter=d, drill=drill))
    # Embedded holes with no net are obstacles, never layer transitions for routing.
    for i, v in enumerate(board.get("footprint_vias", [])):
        x, y, radius = v["x"], v["y"], (v["diameter"]+1)//2
        require(v["net"] is None, "封装孔网络需另行核对")
        pads.append(dict(id=f"E{i}", net=None, layer="2", domain="board", drill=0,
                         box=[x-radius,y-radius,x+radius,y+radius]))
    holes = [dict(id=k, center=[x,y], drill=d) for k, (x,y,d) in board["holes"].items()]
    stamp = digest(board)
    return dict(unit=board["unit"], board=board["board"], layers=["1","2"], source=stamp,
                rules=minimums, minimums=minimums, background="board", zones={}, nets=nets,
                keepouts=board["keepouts"], pads=pads, lines=lines, vias=vias, holes=holes,
                copper=[], mask=dict(source=stamp, expansion=cfg["mask"], min_web=1, min_track=1))


def _connected(board):
    """Conservative connectivity by pad anchors and trace capsules, including mid-segment branches."""
    networks = defaultdict(list)
    for pad in board["pads"]:
        if pad["net"] is not None:
            networks[pad["net"]].append((3 if pad["drill"] else 1, pad["at"], pad["at"], 0, "pad"))
    for net, layer, width, x, y, u, v in board["lines"]:
        networks[net].append((layer, (x,y), (u,v), width/2, "line"))
    for net, x, y, d, _ in board["vias"]:
        networks[net].append((3, (x,y), (x,y), d/2, "via"))
    for net, rows in networks.items():
        links = list(range(len(rows)))
        faces = defaultdict(int)

        def root(i):
            while i != links[i]:
                links[i] = links[links[i]]
                i = links[i]
            return i

        for i, j in combinations(range(len(rows)), 2):
            a, x, y, r, _ = rows[i]
            b, u, v, t, _ = rows[j]
            if a & b and pcb_rules._line_gap(x,y,u,v) <= r+t:
                links[root(i)] = root(j)
                faces[i] |= b
                faces[j] |= a
        require(len({root(i) for i in range(len(rows))}) == 1 and
                all(faces[i] == 3 for i,row in enumerate(rows) if row[-1]=="via"), "断线或单面过孔 " + net)


def _review(board):
    require(board["unit"] == "um" and board["board"][:2] == [0,0] and not board.get("blocked")
            and board.get("release_allowed") is False, "仅接受完整的待审双层候选")
    native._coverage(board["lines"])
    for alternate in ([False, True] if any("raw_bbox" in p for p in board["pads"]) else [False]):
        result = pcb_rules.check_rules(_geometry(board, alternate))
        require(not result["violations"], "铜或孔预检拒绝 " + str(result["violations"][:3]))
    _connected(board)


def _prepare(folder, expected, board):
    from .board_labels import placement
    inputs = board["inputs"]
    require(inputs["expected_sha256"] == digest(expected), "独立针表已变化")
    src = folio_source.source(folder, expected, project_sha256=inputs["project_sha256"],
                              input_sha256=inputs["input_sha256"])
    validated = folio_source.check_board(src, board)
    _review(board)
    points = placement(board, {p["ref"]: {"id":p["ref"]} for p in src["parts"]})
    labels = [row[1:] for row in points]
    key = {k:src[k] for k in ("pcb","pages","schematic")}
    counts = {k:validated[k] for k in ("parts","pads","nc","nets")}
    counts.update({k:len(board[k]) for k in ("lines","vias","holes")})
    receipt = dict(mode="preview", status="review_required", release_allowed=False, counts=counts,
                   labels=labels, source_sha256=digest(src), board_sha256=digest(board), key=key)
    receipt["approval"] = digest(receipt)
    return src, receipt


def preview(folder, expected, board):
    """Bind explicit board geometry, independent expected ledger, source and new-copy operation."""
    return _prepare(folder, expected, board)[1]


def _ledger(src):
    keys = ("ref","code","uid","footprint","pins")
    return dict(parts=[{k:p[k] for k in keys} for p in src["parts"]],
                source_sha256=src["source_sha256"])


def _bindings(src, board, read):
    """Prove library vias separately from physical pins. The PCB adds a PAD_NET for each."""
    parts = {p["ref"]:p for p in board["parts"]}
    links = {}
    for p in src["parts"]:
        ref = p["ref"]
        pads = [q for q in board["pads"] if q["ref"] == ref]
        for v in src["footprints"][p["footprint"]]["vias"]:
            owner = folio_source._via(parts[ref], v, pads)["owner"]
            name = dict(p["pins"])[owner]
            require(name and v["via_id"] not in dict(p["pins"]), "封装孔归属不明确 " + ref)
            links[ref,v["via_id"]] = name
    normalized, embedded = [], {}
    for item in read["items"]:
        pads = []
        for pin, net, uid in item["pads"]:
            key = (item["ref"], pin)
            if key in links:
                require(uid == pin and net == links.pop(key), "封装孔身份或归网不符 " + item["ref"])
                identity = json.dumps(["PAD_NET",item["id"],pin,uid], ensure_ascii=False, separators=(",",":"))
                embedded[identity] = dict(partitionId="",padNet=net,padLen=None,propagationDelay=None,attrsMap=None)
            else:
                pads.append([pin,net,uid])
        normalized.append(dict(item,pads=pads))
    require(not links, "未回读完整封装孔")
    return dict(read, items=normalized), embedded


def _parts(src, board, read, *, positioned):
    normal, _ = _bindings(src, board, read)
    return native._components(_ledger(src), normal, board if positioned else None)


def _inspect_vias(src, board, items, read):
    """The standalone via API also reports transformed holes inside placed footprints."""
    placed = {p["ref"]:p for p in board["parts"]}
    rows = {uid:values for uid,*values in read["embedded"]}
    require(len(rows)==len(read["embedded"]), "封装孔重复")
    for p in src["parts"]:
        ref = p["ref"]
        for local in src["footprints"][p["footprint"]]["vias"]:
            q = folio_source._via(placed[ref], local, [pad for pad in board["pads"] if pad["ref"]==ref])
            net = dict(p["pins"])[q["owner"]]
            key = items[ref]["id"] + local["via_id"]
            require(key in rows and len(rows[key]) == 5 and rows[key][0] == net and
                    [native._um(v) for v in rows[key][1:]] ==
                    [q["x"],q["y"],q["diameter"],q["hole"]], "封装内孔位置或归网不符 " + ref)
            del rows[key]
    require(not rows, "多出封装孔")


def _holes(board, observed, created):
    planned = board["holes"]
    drilled = {uid: values for uid,*values in observed["holes"]}
    require(len(drilled) == len(observed["holes"]) == len(observed["holeDetails"]) ==
            len(planned) == len(created) and set(created) == drilled.keys(), "独立安装孔数量或身份变化")
    seen = {}
    for uid, name, layer, net, plated, shape, hole, locked in observed["holeDetails"]:
        require(uid in drilled and name in planned and name not in seen and net == "" and layer == 12 and
                plated is locked is False and hole[0] == "ROUND" and shape[0] == "ELLIPSE" and
                len(shape) == 3 and len(hole) == 2 and len(drilled[uid]) == 3 and
                all(abs(v-u/25.4) <= .051 for v,u in zip(drilled[uid]+shape[1:]+hole[1:],
                    planned[name]+[planned[name][2]]*3)), "安装孔位置、孔壁或尺寸不符 " + str(name))
        seen[name] = uid
    require(set(seen.values()) == set(created), "安装孔映射错误")


def _lands(board, items, read):
    expected = {(q["ref"],q["pin"]):q for q in board["pads"]}
    seen = set()
    for ref, pin, net, x, y, angle, layer, shape, hole, relative, plated, parent, pid in read["lands"]:
        p = expected[ref,pin]
        require((ref,pin) not in seen and parent == items[ref]["id"] and
                pid == parent + next(z[2] for z in items[ref]["pads"] if z[0] == pin) and
                net == (p["net"] or "") and
                all(abs(v*25.4-u) <= 1.78 for v,u in zip((x,y),p["at"])) and
                layer == (12 if p["drill"] else 1), "导入焊盘身份或坐标变化 " + ref + "." + pin)
        if p.get("slot"):
            require(hole[0]=="SLOT" and sorted(native._um(v) for v in hole[1:])==sorted(p["slot"]) and
                    plated is True and abs((angle+relative)/90-round((angle+relative)/90)) < 1e-8 and
                    round((angle+relative)/90)%2 == int(p["slot"][1]>p["slot"][0]), "槽孔方向不符 " + ref)
        elif p["drill"]:
            require(plated is True and hole and len(hole) == 2 and hole[0] == "ROUND" and
                    native._um(hole[1]) == p["drill"], "镀孔形状或直径不符 " + ref + "." + pin)
        seen.add((ref,pin))
    require(seen == expected.keys(), "缺少导入焊盘")


def _hole_conflicts(read):
    """Preserve contradictory top-layer SDK observations. Never infer a drill from a pad outline."""
    return [dict(ref=row[0], pin=row[1], layer=row[6], expected_drill_um=0, sdk_hole_mil=row[8])
            for row in read["lands"] if row[6] == 1 and row[8] not in (None, ["ROUND", 0])]


def _batch(rows, limit=16000):
    """Bound command size before calling a writing action, including JSON string escaping."""
    import json
    batch, used = [], 0
    for row in rows:
        cost = len(json.dumps(row)) * 2 + 2
        require(cost <= limit, "铜线参数过长")
        if used+cost > limit:
            yield batch
            batch, used = [], 0
        batch.append(row)
        used += cost
    if batch:
        yield batch


def _run(project, src, board, review):
    key = review["key"]
    folder = project.folder
    with project.opened(settle=True):
        store(folder, "native-import-start.json", dict(approval=review["approval"]))
        imported = native._invoke(project, key, "import")
        store(folder, "native-import.json", imported)
        items = _parts(src, board, imported, positioned=False)
        points = [[items[p[0]]["id"], *p] for p in review["labels"]]
        holes = [[name,*coords] for name,coords in board["holes"].items()]
        placed = native._invoke(project, key, "place", board=board["board"], points=points, holes=holes)
        store(folder, "native-place.json", dict(placed, points=points))
        seen = native._invoke(project, key, "inspect")
        store(folder, "native-inspect.json", seen)
        _placed(src, board, imported, placed, seen)
        _copper(project, key, board)
    return imported, placed


def _placed(src, board, imported, placed, seen):
    before = _parts(src, board, imported, positioned=False)
    now = _parts(src, board, seen, positioned=True)
    require(all(row["id"]==before[ref]["id"] for ref,row in now.items()), "器件身份发生变化")
    _holes(board, seen, placed["holes"])
    _lands(board, now, seen)
    _inspect_vias(src, board, now, seen)


def _copper(project, key, board):
    for op in ("vias","lines"):
        for index, rows in enumerate(_batch(board[op])):
            result = native._invoke(project, key, op, rows=rows)
            store(project.folder, f"native-{op}-{index}.json", result)
            require(len(rows) == len(result["ids"]) and all(result["ids"]), "布线回执缺失")


def _finish(project, folder, src, board, review, original, version, imported, placed):
    pages = len(src["pages"])
    target = project.folder
    raw = native._unchanged(folder, src["project_sha256"], original, target, pages=pages)
    saved = fingerprint(target, pages=pages)
    with project.opened(settle=True):
        read = native._invoke(project, review["key"], "read")
        store(target, "native-readback.json", read)
    native._unchanged(folder, src["project_sha256"], original, target, pages=pages)
    require(fingerprint(target, pages=pages)==saved, "重开时工程内容改变")
    rules, errors = verify(src, board, raw, imported, placed, read)
    result = dict(mode="eda", status="rejected" if errors else "review_required",
                  consistent=not errors, release_allowed=False, bridge=version, folder=target.as_posix(),
                  approval=review["approval"], project_sha256=saved, source_sha256=src["project_sha256"],
                  board_sha256=digest(board), readback_sha256=digest(read), rules_sha256=rules,
                  lines=len(read["lines"]), vias=len(read["vias"]), ratlines=read["ratlines"],
                  drc=read["drc"]["totalCount"], differences=errors,
                  hole_conflicts=_hole_conflicts(read))
    store(target, "native-report.json", result)
    return result


def apply(folder, expected, board, *, approval):
    """Use a confirmed review once; always preserve the original and every partial copy."""
    folder = run_folder(folder)
    board = deepcopy(board)
    src, review = _prepare(folder, expected, board)
    require(approval == review["approval"], "多页板图确认已过期")
    pages, sha = len(src["pages"]), src["project_sha256"]
    original = files_of(folder, pages=pages)
    # Reserve the approved operation before opening an editor, not after the first side effect.
    reservation = folder.parent / ("folio-board-" + approval)
    reservation.mkdir()
    project = restore(original, sha, pages=pages)
    target = project.folder
    store(reservation, "target.json", dict(folder=target.name, approval=approval))
    store(target, "native-source.json", dict(review=review, source=src, board=board))
    try:
        version = project.check_host()
        require(version.split(".")[:3] == ["4","1","128"], "未核验的 PCB 宿主")
        require(fingerprint(folder, pages=pages)==fingerprint(target, pages=pages)==sha,
                "导入前原件或独立副本变化")
        imported, placed = _run(project, src, board, review)
        return _finish(project, folder, src, board, review, original, version, imported, placed)
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
        store(target, "native-failure.json", dict(reason=str(exc)))
        raise EdaError(f"PCB 副本 {target.name} 已保留，禁止重放 · {exc}") from exc


def _embedded_pads(raw, src, items):
    actual = folio_source._footprints(raw)
    require(actual == src["footprints"], "PCB 内嵌封装与多页原件不符")
    for p in src["parts"]:
        fp = actual[p["footprint"]]
        require({n:uid for n,_,uid in items[p["ref"]]["pads"]} ==
                {n:v["pad_id"] for n,v in fp["pads"].items()}, "原生焊盘身份不符 " + p["ref"])


def _mounting(board, pads, read):
    names = {uid:name for uid,name,*_ in read["holeDetails"]}
    require(names.keys()==pads.keys(), "安装孔存档身份变化")
    for uid, p in pads.items():
        h = p["hole"]
        x, y, d = board["holes"][names[uid]]
        require(p["num"] == names[uid] and p["plated"] is p["locked"] is False and
                p["layerId"] == 12 and not p["netName"] and h["holeType"]=="ROUND" and
                [native._um(v) for v in (p["centerX"],p["centerY"],h["width"],h["height"])] ==
                [x,y,d,d], "安装孔存档不符")


def verify(src, board, raw, imported, placed, read):
    """Check persisted objects independently of the fresh session's DRC outcome."""
    ledger = _ledger(src)
    before = _parts(src, board, imported, positioned=False)
    items = _parts(src, board, read, positioned=True)
    require(all(row["id"]==before[ref]["id"] for ref,row in items.items()), "重开器件身份变化")
    _holes(board, read, placed["holes"])
    _lands(board, items, read)
    _inspect_vias(src, board, items, read)
    rules = native._archive(raw, src["pcb"], board, ledger, items, read, placed["outline"], folio=src)
    errors = []
    try:
        native._check_rules(read)
    except EdaError as exc:
        errors.append(str(exc))
    return rules, errors
