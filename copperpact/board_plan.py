"""Bounded offline placement, two-layer routing and independent copper checks."""

from collections import defaultdict
from copy import deepcopy
from heapq import heappop, heappush
from itertools import product
from math import isqrt

from . import board_signal, pcb_place, pcb_rules
from .contract import digest, fields, string
from .pad_polygon import bounds as polygon_bounds


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _pair(values):
    _require(type(values) is list and len(values) == 2 and
             all(type(x) is int and abs(x) < 10**7 for x in values), "需要整数微米坐标")
    return values


def _options(spec):
    _require(type(spec) is dict and type(spec.get("parts")) is list
             and 1 <= len(spec["parts"]) <= 1024, "需要非空器件列表")
    options = []
    for p in spec["parts"]:
        _require(type(p) is dict and p.get("side", "Top") in ("Top","Bottom")
                 and not ("rotation" in p and "rotations" in p), "器件板面或角度约束冲突")
        angles = p.get("rotations", [p.get("rotation", 0)])
        _require(type(angles) is list and 1 <= len(angles) <= 4 and all(
            type(a) is int and a in (0,90,180,270) for a in angles) and
            len(set(angles)) == len(angles), "需要不重复的直角方向列表")
        options.append(angles)
    return options


def _candidates(options):
    first = tuple(a[0] for a in options)
    yield first
    for i in range(1, max(map(len, options))):
        yield tuple(a[i % len(a)] for a in options)
    for i, angles in enumerate(options):
        for a in angles[1:]:
            yield first[:i] + (a,) + first[i+1:]
    yield from product(*options)


def _pose(spec, angles):
    oriented = deepcopy(spec)
    for p, angle in zip(oriented["parts"], angles):
        p.pop("rotations", None)
        p["rotation"] = angle
        bottom = p.get("side") == "Bottom"

        def transform(point):
            x,y = _pair(point)
            if bottom:
                x = -x
            for _ in range(angle//90):
                x,y = -y,x
            return [x,y]

        _require(type(p.get("box")) is list and len(p["box"]) == 4, "缺少器件外廓")
        l,b = _pair(p["box"][:2])
        r,t = _pair(p["box"][2:])
        _require(l < r and b < t, "器件外廓退化")
        points = [transform([x,y]) for x in (l,r) for y in (b,t)]
        p["box"] = [f(axis) for f in (min,max) for axis in zip(*points)]
        _require(type(p.get("pads")) is list, "缺少焊盘表")
        for pad in p["pads"]:
            _require(type(pad) is dict, "焊盘数据无效")
            if pad.get("shape") == "polygon":
                polygon_bounds(pad)
                pad["polygon"] = [transform(point) for point in pad["polygon"]]
            pad["at"] = transform(pad.get("at"))
            _pair(pad.get("size"))
            if angle % 180:
                pad["size"] = pad["size"][::-1]
            _require(not bottom or pad.get("drill") == 0, "底面只支持贴片件")
    return oriented


def _placement(spec):
    fields(spec, ("unit", "board", "rules", "parts", "keepouts"))
    board, rules = spec["board"], spec["rules"]
    _require(type(board) is list and board[:2] == [0, 0] and min(_pair(board[2:])) > 0,
             "需要零原点矩形板框")
    dimensions = "edge gap grid clearance width step limit".split()
    _require(type(rules) is dict, "板级规则无效")
    fields(rules, set(dimensions) | {"mask", "bridge"} |
           ({"widths", "dense", "plane", "pairs"} & rules.keys()))
    _require(type(rules.get("dense", False)) is bool, "拥挤板选项须为布尔值")
    _require(all(type(rules[k]) is int and 0 < rules[k] <= 10**7 for k in dimensions)
             and type(rules["mask"]) is int and 0 <= rules["mask"] < 10**7, "板级规则无效")
    via = rules["bridge"]
    if via is not None:
        fields(via, ("diameter", "drill", "ring", "clearance"))
        _require(all(type(n) is int and 0 < n <= 10**7 for n in via.values()) and
                 via["diameter"] >= via["drill"] + 2*via["ring"], "过孔尺寸或孔环无效")
    _require(type(spec["parts"]) is list, "需要器件列表")
    rows, uids = [], set()
    for p in spec["parts"]:
        _require(type(p) is dict, "器件数据无效")
        optional = p.keys() & {"fixed", "target", "region"}
        labels = p.keys() & {"package", "manufacturer"}
        fields(p, set("ref group box code footprint mpn uid pads".split()) | optional | labels |
               (p.keys() & {"rotation","side"}))
        for key in ("code", "footprint", "mpn", "uid", *labels):
            string(p[key])
        _require(p["uid"] not in uids, "器件身份重复 " + p["uid"])
        uids.add(p["uid"])
        _require(type(p["pads"]) is list and p["pads"], "器件缺少焊盘")
        nets, pins = {}, set()
        for pad in p["pads"]:
            _require(type(pad) is dict, "焊盘数据无效")
            extra = {"polygon"} if pad.get("shape") == "polygon" else set()
            fields(pad, {"pin", "net", "at", "size", "drill"} | ({"shape"} & pad.keys()) | extra)
            string(pad["pin"])
            _require(pad["pin"] not in pins, "重复焊盘编号 " + pad["pin"])
            pins.add(pad["pin"])
            if pad["net"] is not None:
                string(pad["net"])
                nets[pad["net"]] = None
        rows.append(dict(ref=p["ref"], group=p["group"], box=p["box"], nets=list(nets),
                         **{k: p[k] for k in optional}))
    widths = rules.get("widths", {})
    _require(type(widths) is dict and widths.keys() <= {n for row in rows for n in row["nets"]} and
             all(type(v) is int and rules["width"] <= v <= 10**7 for v in widths.values()),
             "分网线宽须对应实际网络且不低于基准")
    return dict(unit=spec["unit"], board=board, edge=rules["edge"], gap=rules["gap"],
                grid=rules["grid"], keepouts=spec["keepouts"], parts=rows)


def _absolute(spec, layout):
    rules = spec["rules"]
    bridge = rules["bridge"]
    gap = rules["clearance"]
    ring = bridge["ring"] if bridge else 1
    parts, pads, geometry, drills = [], [], [], {}
    for p in spec["parts"]:
        ref = p["ref"]
        anchor = layout["points"][ref]
        _require(all(0 <= x <= bound for x, bound in zip(anchor, spec["board"][2:])),
                 "装配原点超出板框 " + ref)
        part = {k: v for k, v in p.items() if k != "pads"}
        drilled = bool(p["pads"][0]["drill"])
        part.update(at=anchor, box=layout["boxes"][ref], rotation=p.get("rotation",0),
                    assembly="pth" if drilled else "smd")
        side = 2 if p.get("side") == "Bottom" else 1
        parts.append(part)
        l, b, r, t = p["box"]
        for pad in p["pads"]:
            dx, dy = _pair(pad["at"])
            w, h = _pair(pad["size"])
            d = pad["drill"]
            _require(min(w, h) > 0 and type(d) is int and d >= 0 and bool(d) == drilled,
                     "焊盘尺寸、钻孔或装配方式不一致 " + ref)
            shape = pad.get("shape", "circle" if d else "rect")
            _require(shape in ("rect", "polygon") or (shape == "circle" and w == h)
                     or (shape == "oval" and w != h), "焊盘形状不符 " + ref)
            _require(not d or min(w, h) >= d + 2*ring, "通孔须留出孔环 " + ref)
            extra = {}
            if shape == "polygon":
                # The electrical anchor can be far from the bounding-box centre.
                left, bottom, right, top = polygon_bounds(pad)
                extra["polygon"] = [[anchor[0]+u, anchor[1]+v] for u, v in pad["polygon"]]
            else:
                # Round away from the pad, even for odd diameters.
                rx, ry = (w+1)//2, (h+1)//2
                left, bottom, right, top = dx-rx, dy-ry, dx+rx, dy+ry
            _require(l <= left and b <= bottom and r >= right and t >= top,
                     "器件外廓未覆盖焊盘 " + ref)
            x, y = anchor[0]+dx, anchor[1]+dy
            box = [anchor[0]+left, anchor[1]+bottom, anchor[0]+right, anchor[1]+top]
            key = f"pad-{len(pads)}"
            drills[key] = d
            geometry.append([key, pad["net"], 0 if d else side, x, y, *box])
            pads.append(dict(ref=ref, pin=pad["pin"], net=pad["net"], at=[x, y],
                             size=[w, h], drill=d, shape=shape, **extra))
    _pad_clearance(spec["board"], geometry, gap, rules["mask"])
    candidate = dict(unit="um", board=spec["board"], rules=rules, parts=parts, pads=pads)
    return candidate, _routing(spec, geometry), drills


def _routing(spec, geometry):
    rules = spec["rules"]
    bridge, gap = rules["bridge"], rules["clearance"]
    ring = bridge["ring"] if bridge else 1
    # The search API always allocates a hole mask. Zero allowed transitions
    # disables it completely when the caller has not supplied a via geometry.
    if bridge:
        diameter, drill, clear = bridge["diameter"], bridge["drill"], max(gap, bridge["clearance"])
    else:
        diameter, drill, clear = 3, 1, gap
    routing = dict(unit="um", board=spec["board"][2:], edge=rules["edge"], gap=gap, pitch=rules["step"],
                   via=[diameter, drill, ring, clear, diameter+clear], keepouts=spec["keepouts"],
                   min_width=rules["width"], pads=geometry, budget=25000)
    return routing


def check_routed_copper(board, outlines):
    """Recover pad geometry from the CAM input, without placement or route search."""
    geometry, drills = [], {}
    bottom = {p["ref"] for p in board["parts"] if p.get("side") == "Bottom"}
    for i, pad in enumerate(board["pads"]):
        x, y = pad["at"]
        ref, pin = pad["ref"], pad["pin"]
        a, b = [(n+1)//2 for n in pad["size"]]
        box = outlines.get((ref, pin), (x-a, y-b, x+a, y+b))
        key = f"pad-{i}"
        drills[key] = pad["drill"]
        layer = 0 if pad["drill"] else 2 if ref in bottom else 1
        geometry.append([key, pad["net"], layer, x, y, *box])
    rules = board["rules"]
    _require(type(board.get("keepouts")) is list, "缺少参考铜禁区")
    routing = _routing(board, geometry)
    _geometry(routing, drills, rules, board["lines"], board["vias"])
    lines = board_signal.verify(board, routing)
    _connected(geometry, lines, board["vias"], rules["limit"])


def _pad_clearance(board, pads, gap, mask):
    """Include NC, same-net and drilled pads in the pad and mask web check."""
    reach = max(gap, 2*mask + 1)
    active = []
    for key, _, _, _, _, *box in sorted(pads, key=lambda row: row[5]):
        l, b, r, t = box
        _require(min(l, b, board[2]-r, board[3]-t) >= mask, "阻焊开窗超出板框 " + key)
        active = [(k, other) for k, other in active if other[2]+reach > l]
        for k, other in active:
            _require(pcb_place._clear(box, other, reach), "焊盘间距或阻焊桥不足 " + k + " / " + key)
        active.append((key, box))


def _nets(pads):
    by_net = defaultdict(list)
    for _, net, _, x, y, *_ in pads:
        if net is not None:
            by_net[net].append((x, y))
    _require(by_net, "缺少已连接网络")
    for name, points in by_net.items():
        _require(len(points) > 1, "单端网络须先核对或明确空接 " + name)
    return by_net


def _length(x, y, u, v):
    return isqrt((x-u)**2 + (y-v)**2 - 1) + 1


def _route(spec, rules):
    """Try different net priorities, never different geometric limits."""
    by_net = _nets(spec["pads"])
    # Stable ties use pad order. Renaming a net cannot change its priority.
    span = {n: sum(max(axis)-min(axis) for axis in zip(*p)) for n, p in by_net.items()}
    priority = sorted(by_net, key=lambda n: (len(by_net[n]), span[n]))
    attempted = set()
    for _ in range(3):
        key = tuple(priority)
        if key in attempted:
            break
        attempted.add(key)
        jobs = [[n, [rules.get("widths",{}).get(n,rules["width"])],
                 2 if rules["bridge"] else 0] for n in priority]
        result = board_signal.batch(dict(spec, jobs=jobs, lines=[], vias=[], connected=[], preferred=[]),
                                    rules)
        blocked = dict.fromkeys(result["remaining"])
        _require(not result["unselected"], "布线遗漏网络")
        for path in result["routes"]:
            if sum(_length(*row[3:]) for row in path["lines"]) > rules["limit"]:
                blocked[path["lines"][0][0]] = None
        if not blocked:
            return result["lines"], result["vias"]
        # Restart from a clean grid with blocked nets first.
        priority = sorted(reversed(priority), key=lambda n: n not in blocked)
    raise ValueError("有限搜索后仍未布通或超出长度限制 " + "、".join(blocked))


def _connected(pads, lines, vias, limit=10**7):
    """Rebuild an independent graph of the final copper, including merged lines."""
    nodes, through, holes = defaultdict(set), defaultdict(set), defaultdict(set)
    for _, net, layer, x, y, *_ in pads:
        if net is not None:
            nodes[net].add((layer or 1, x, y))
            if not layer:
                through[net].add((x, y))
    for net, x, y, *_ in vias:
        holes[net].add((x, y))
    for net, side, _, x, y, u, v in lines:
        _require(x == u or y == v or abs(x-u) == abs(y-v), "非八方向走线")
        nodes[net].update(((side, x, y), (side, u, v)))
    by_net = _nets(pads)
    _require(nodes.keys() == by_net.keys() and holes.keys() <= nodes.keys(), "铜层有未知网络")
    for net, points in nodes.items():
        graph = defaultdict(dict)
        for x, y in through[net] | holes[net]:
            a, b = (1, x, y), (2, x, y)
            points.update((a, b))
            graph[a][b] = graph[b][a] = 0
        # An interior terminal on a merged segment must split it into edges.
        # Layers and nets remain separate, including at coincident endpoints.
        index = defaultdict(list)
        for side, x, y in points:
            for axis, offset in enumerate((x, y, x+y, x-y)):
                index[side, axis, offset].append((side, x, y))
        for name, side, _, x, y, u, v in lines:
            if name != net:
                continue
            axis = 0 if x == u else 1 if y == v else 2 if x+y == u+v else 3
            offset = (x, y, x+y, x-y)[axis]
            cut = sorted(p for p in index[side, axis, offset]
                         if (x-p[1])*(u-p[1]) <= 0 and (y-p[2])*(v-p[2]) <= 0)
            for a, b in zip(cut, cut[1:]):
                _require(a not in graph[b], "同网线段重复覆盖 " + net)
                graph[a][b] = graph[b][a] = _length(*a[1:], *b[1:])
        for x, y in holes[net]:
            _require(min(len(graph[side, x, y]) for side in (1, 2)) > 1, "过孔未连接两面 " + net)
        terminals = {(side or 1, x, y) for _,n,side,x,y,*_ in pads if n == net}
        seen, pending = set(), [next(iter(terminals))]
        while pending:
            p = pending.pop()
            if p not in seen:
                seen.add(p)
                pending.extend(graph[p].keys() - seen)
        _require(seen == points, "有未接焊盘或孤立铜线 " + net)
        _bounded_tree(graph, terminals, holes[net], limit, net)


def _bounded_tree(graph, terminals, holes, limit, net):
    """Pad-to-pad paths must span the net within each pair's length and via limits."""
    reached = {min(terminals)}
    pending = list(reached)
    while pending and reached != terminals:
        start = pending.pop()
        costs = {(start, 0): 0}
        queue = [(0, start, 0)]
        while queue:
            cost, p, used = heappop(queue)
            if cost != costs[p, used]:
                continue
            if p in terminals and p not in reached:
                pending.append(p)
                reached.add(p)
            for q, length in graph[p].items():
                count = used + (not length and p[1:] in holes)
                total = cost + length
                if count <= 2 and total < costs.get((q, count), limit+1):
                    costs[q, count] = total
                    heappush(queue, (total, q, count))
    _require(reached == terminals, "连接超出长度或过孔限制 " + net)


def _geometry(spec, drills, constraints, lines, vias):
    """Recheck complete continuous geometry separately from grid search."""
    pads = [dict(id=key, net=net, domain="board", layer="*" if not side else str(side),
                 box=box, drill=drills[key]) for key, net, side, _, _, *box in spec["pads"]]
    _require(type(lines) is list and type(vias) is list and len(lines) + len(vias) <= 20000,
             "铜层数据无效")
    _require(not vias or constraints["bridge"], "未允许换层过孔")
    tracks, holes = [], []
    for i, row in enumerate(lines):
        _require(type(row) is list and len(row) == 7 and all(type(n) is int for n in row[1:]),
                 "线段字段无效")
        net, side, width, x, y, u, v = row
        _require(type(net) is str and side in (1, 2) and width ==
                 constraints.get("widths",{}).get(net,spec["min_width"]), "线路板面或宽度不符")
        tracks.append(dict(id=f"track-{i}", net=net, layer=str(side), width=width,
                           start=[x, y], end=[u, v]))
    for i, row in enumerate(vias):
        _require(type(row) is list and len(row) == 5 and all(type(n) is int for n in row[1:]),
                 "过孔字段无效")
        net, x, y, diameter, drill = row
        _require([diameter, drill] == spec["via"][:2], "过孔尺寸不符")
        holes.append(dict(id=f"via-{i}", net=net, center=[x, y], diameter=diameter, drill=drill))
    gap = spec["gap"]
    diameter, via_drill, ring, clearance, spacing = spec["via"]
    # The rule engine measures via-to-pad and via-to-track from the drill.
    # Add the annulus so the requested distance holds at the copper edge.
    drill_clearance = clearance + (diameter-via_drill+1)//2
    # Positive-integer minima for undeclared and unused object types are
    # geometric checks only. This is not a factory process specification.
    rules = dict(width=spec["min_width"], clearance=gap, edge=spec["edge"], smd_size=1,
                 smd_gap=gap, via_drill=via_drill, via_ring=ring, pth_drill=1, pth_ring=ring,
                 via_track=drill_clearance, pth_track=gap, via_pad=drill_clearance,
                 via_gap=spacing-via_drill, hole_gap=gap, npth_drill=1, npth_gap=gap, isolation=gap)
    source = digest(spec)
    audit = pcb_rules.check_rules(dict(
        unit="um", board=[0, 0, *spec["board"]], layers=["1", "2"], source=source,
        rules=rules, minimums=rules, background="board", zones={},
        nets=dict.fromkeys(_nets(spec["pads"]), "board"), keepouts=spec["keepouts"],
        pads=pads, lines=tracks, vias=holes, holes=[], copper=[],
        mask=dict(source=source, expansion=constraints["mask"], min_web=1, min_track=1)))
    if audit["violations"]:
        fault = audit["violations"][0]
        raise ValueError("铜箔或钻孔几何不符 " + fault["rule"] + " " + " / ".join(fault["ids"]))


def verify(spec, board):
    """Verify against the original inputs, without rerunning the placement or route search."""
    options = _options(spec)
    _require(type(spec.get("rules")) is dict, "板级规则无效")
    extras = {"routing_review", "keepouts"} if board_signal.enabled(spec["rules"]) else set()
    fields(board, {"unit", "board", "rules", "parts", "pads", "lines", "vias"} | extras)
    _require(type(board["parts"]) is list and len(board["parts"]) == len(options), "缺少器件记录")
    points, chosen = {}, []
    for p, angles in zip(board["parts"], options):
        _require(type(p) is dict and "at" in p and type(p.get("ref")) is str, "缺少器件原点")
        _require(type(p.get("rotation")) is int and p["rotation"] in angles, "转角超出授权约束")
        chosen.append(p["rotation"])
        points[p["ref"]] = p["at"]
    spec = _pose(spec, chosen)
    placement = _placement(spec)
    layout = pcb_place.check(placement, points)
    expected, routing, drills = _absolute(spec, layout)
    for k, value in expected.items():
        _require(digest(board[k]) == digest(value), "板框、规则、器件或焊盘不符 " + k)
    _geometry(routing, drills, spec["rules"], board["lines"], board["vias"])
    ordinary = board_signal.verify(board, routing)
    _connected(routing["pads"], ordinary, board["vias"], spec["rules"]["limit"])
    return True


def _retry(spec, failures):
    """Bound the combined placement/routing work across all requested orientations."""
    from .dense_place import alternatives
    from .dense_route import route

    def layouts(oriented, previous):
        if previous:
            yield previous, None
        for layout in alternatives(_placement(oriented)):
            if not previous or layout["points"] != previous["points"]:
                yield layout, _route

    # Interleave alternatives so that the first pose cannot consume every retry.
    pending = []
    for angles, previous in failures:
        oriented = _pose(spec, angles)
        pending.append((oriented, layouts(oriented, previous)))
    reasons = []
    attempts = 0
    while pending and attempts < 6:
        oriented, candidates = pending.pop(0)
        try:
            candidate = next(candidates, None)
            if candidate is None:
                continue
            layout, initial = candidate
            pending.append((oriented, candidates))
            attempts += 1
            board, routing, drills = _absolute(oriented, layout)

            def validate(lines, vias):
                _geometry(routing, drills, spec["rules"], lines, vias)
                _connected(routing["pads"], lines, vias, spec["rules"]["limit"])
                if board_signal.enabled(spec["rules"]):
                    trial = dict(board, lines=lines, vias=vias)
                    board_signal.finish(trial, routing)
                    _geometry(routing, drills, spec["rules"], trial["lines"], vias)

            board["lines"], board["vias"] = route(routing, spec["rules"], initial, validate)
            board_signal.finish(board, routing)
            verify(spec, board)
            return deepcopy(board)
        except ValueError as exc:
            reasons.append(str(exc))
    if reasons:
        raise ValueError(f"{attempts} 组拥挤板候选未通过 · {reasons[-1]}")
    raise ValueError("未找到满足约束的备选布局")


def plan(spec):
    """Return a complete review candidate or raise without mutating the input."""
    options = _options(spec)
    attempted, best, score, failure = set(), None, None, None
    failures = []
    for angles in _candidates(options):
        if len(attempted) >= 12:
            break
        if angles in attempted:
            continue
        attempted.add(angles)
        oriented = _pose(spec, angles)
        placement = _placement(oriented)
        layout = None
        try:
            layout = pcb_place.place(placement)
            board, routing, _ = _absolute(oriented, layout)
            board["lines"], board["vias"] = _route(routing, spec["rules"])
            board_signal.finish(board, routing)
            verify(spec, board)
        except ValueError as exc:
            failure = exc
            failures.append((angles, layout))
            continue
        rank = (len(board["vias"]), sum(_length(*line[3:]) for line in board["lines"]),
                len(board["lines"]))
        if score is None or rank < score:
            score, best = rank, board
    if best is None:
        if spec["rules"].get("dense"):
            return _retry(spec, failures)
        raise ValueError(f"{len(attempted)} 组方向均未通过 · {failure}") from failure
    return deepcopy(best)
