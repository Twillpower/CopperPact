"""Preview removal of intact generated tracks and replacement by complete trees."""

from collections import defaultdict
from pathlib import Path
import os
import shutil
import subprocess

from .contract import canonical, decode, digest, fields, string
from .pcb_batch import _apart, _bounds, _box, _expand, _list, _shape, _size


def _check(ok, reason="重布线约束或对象无效"):
    if not ok:
        raise ValueError(reason)


def _inside(w, h, x, y):
    return type(x) is type(y) is int and 0 < x < w and 0 < y < h


def _validate(spec):
    if type(spec) is dict and "reference" in spec:
        ref = spec["reference"]
        fields(ref, ("voids", "penalty", "radius"))
        _check(_size(ref["penalty"]) and ref["penalty"] <= 100 and
               _size(ref["radius"]) and ref["radius"] <= 10000)
        for item in _list(ref["voids"]):
            layer, box = _list(item, 2)
            _check(type(layer) is int and layer in (1, 2))
            _box(box)
        board, removed = _validate({k: v for k, v in spec.items() if k != "reference"})
        board["reference"] = ref
        return board, removed
    fields(spec, "unit board edge gap width via pitch keepouts pads lines vias generated "
                 "jobs budget weight bend via_cost back_cost rounds reserve".split())
    w, h = _list(spec["board"], 2)
    diameter, drill, ring, clear, spacing = _list(spec["via"], 5)
    p, gap, width = spec["pitch"], spec["gap"], spec["width"]
    _check(spec["unit"] == "um" and all(_size(x) for x in (
        w, h, *spec["via"], p, gap, width, spec["edge"], spec["budget"],
        spec["rounds"], spec["via_cost"], spec["weight"])))
    _check(clear >= gap and diameter >= drill+2*ring and spacing >= diameter+clear)
    _check(all(type(spec[k]) is int and 0 <= spec[k] <= cap
               for k, cap in (("bend", 100), ("back_cost", 20), ("reserve", 10000))))
    _check(100 <= spec["weight"] <= 300 and spec["rounds"] <= 36 and
           width <= 64*p and 2*p <= min(w, h) and (w//p+1)*(h//p+1) <= 6000000 and
           spec["budget"] <= 3000000 and spec["via_cost"] <= 100000 and
           2*spec["edge"]+width < min(w, h), "寻路资源或板框无效")
    keys, pads = set(), defaultdict(list)
    for q in _list(spec["pads"]):
        key, name, layer, x, y, *bounds = _list(q, 9)
        string(key)
        l, b, r, t = _box(bounds)
        _check(key not in keys and type(layer) is int and layer in (0, 1, 2) and
               _inside(w, h, x, y) and 0 <= l < x < r <= w and 0 <= b < y < t <= h)
        keys.add(key)
        if name is not None:
            string(name)
            pads[name].append(q)
    _check(0 < len(keys) <= 10000)
    for box in _list(spec["keepouts"]):
        _box(box)
    names = set()
    for job in _list(spec["jobs"]):
        n, changes = _list(job, 2)
        string(n)
        _check(n not in names and 2 <= len(pads.get(n, ())) <= 200 and
               type(changes) is int and 0 <= changes <= 24, "重布网或换层上限无效")
        names.add(n)
    _check(0 < len(names) <= 500)
    engine = dict(spec, lines=[], vias=[])
    expected = engine.pop("generated")
    _check(type(expected) is dict)
    seen, removed = set(), []
    for k in ("lines", "vias"):
        for record in _list(spec[k]):
            key, locked, row = _list(record, 3)
            string(key)
            _check(type(locked) is bool and key not in seen)
            seen.add(key)
            n = _list(row, 7 if k == "lines" else 5)[0]
            string(n)
            _check(n in pads)
            if k == "lines":
                _, side, a, x, y, u, v = row
                _check(type(side) is int and side in (1, 2) and _size(a) and
                       _inside(w, h, x, y) and _inside(w, h, u, v))
            else:
                _, x, y, a, b = row
                _check(_inside(w, h, x, y) and _size(a) and _size(b) and a > b)
            if n in names:
                _check(not locked and expected.get(key) == digest([k, key, row]),
                       "自动铜归属不符、手工改动或锁定")
                removed.append(key)
            else:
                engine[k].append(row)
    _check(set(expected) == set(removed), "待替换对象清单不完整")
    return engine, removed


def _run(engine):
    node = shutil.which("node")
    if not node:
        raise ValueError("重布预览需要 Node.js 22 或更高版本")
    worker = Path(__file__).with_name("maze.js")
    try:
        result = subprocess.run([node, "--no-addons", str(worker)], input=canonical(engine).encode(),
                                env={k: v for k, v in os.environ.items()
                                     if k.upper() not in ("NODE_OPTIONS", "NODE_PATH")},
                                capture_output=True, timeout=420)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("重布线搜索超时，保留原铜") from exc
    _check(result.returncode == 0, "寻路进程异常，保留原铜")
    return decode(result.stdout.decode("utf8"))


def _connected(s, row):
    """Reconstruct the net on lattice sites, including interior T junctions."""
    step = s["pitch"]
    parent = {}

    def root(key):
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def join(a, b):
        parent[root(a)] = root(b)

    # A via must meet a trace on each face. Only actual shared lattice sites
    # count as junctions. A near miss within an expanded trace never suffices.
    for _, side, _, x, y, u, v in row["lines"]:
        _check(not any(k % step for k in (x, y, u, v)))
        count = max(abs(u-x), abs(v-y))//step
        a, b = (u-x)//count, (v-y)//count
        for i in range(1, count+1):
            join((side, x, y), (side, x+i*a, y+i*b))
    for _, x, y, _, _ in row["vias"]:
        _check((1, x, y) in parent and (2, x, y) in parent, "过孔未接至两面")
        join((1, x, y), (2, x, y))
    for key, n, face, x, y, *_ in s["pads"]:
        if n != row["name"]:
            continue
        radius = s["width"]//2
        contacts = [(side, u, v) for side in ((face,) if face else (1, 2))
                    for u in range((x-radius)//step*step, x+radius+1, step)
                    for v in range((y-radius)//step*step, y+radius+1, step)
                    if (side, u, v) in parent and (x-u)**2+(y-v)**2 < radius**2]
        _check(contacts, "重布后焊盘未接入")
        for site in contacts:
            join(key, site)
    _check(len({root(k) for k in parent}) == 1, "重布网络存在孤岛")


def _verify(s, routes):
    # Independent of grid ownership, check entire swept segments (including
    # corners and holes) and physical contact with every requested terminal.
    w, h = s["board"]
    width, gap, edge = s["width"], s["gap"], s["edge"]
    dia, drill, _, clear, spacing = s["via"]
    features, holes = [], []
    for key, n, face, x, y, *box in s["pads"]:
        features.append((n, face, _shape(box), 0, "pad"))
    for box in s["keepouts"]:
        features.append((None, 0, _shape(box), 0, "keepout"))
    for n, face, d, x, y, u, v in s["lines"]:
        features.append((n, face, _shape(_bounds(x, y, u, v), (x, y, u, v)), d, "line"))
    for n, x, y, d, _ in s["vias"]:
        features.append((n, 0, _shape((x, y, x, y)), d, "via"))
        holes.append((x, y))

    def add(n, side, shape, d, kind):
        l, b, r, t = shape[:4]
        _check(2*min(l, b, w-r, h-t) >= d+2*edge, "侵入板边")
        margins = {}
        for net, face, other, old, what in features:
            if side and face and side != face:
                continue
            if n == net and not (kind == "via" and what == "pad"):
                continue
            distance = (d+old+1)//2 + (clear if "via" in (kind, what) else gap)
            if distance not in margins:
                margins[distance] = _expand(shape, distance)
            _check(_apart(other, margins[distance]), "新铜间距或禁布区冲突")
        features.append((n, side, shape, d, kind))

    _check([r["name"] for r in routes] == [n for n, _ in s["jobs"]])
    for row in routes:
        n = row["name"]
        _check(row["lines"])
        for name, side, d, x, y, u, v in row["lines"]:
            _check(name == n and d == width and side in (1, 2) and (x, y) != (u, v) and
                   (x == u or y == v or abs(x-u) == abs(y-v)))
            add(n, side, _shape(_bounds(x, y, u, v), (x, y, u, v)), d, "line")
        for name, x, y, d, b in row["vias"]:
            _check(name == n and d == dia and b == drill and
                   all((x-u)**2+(y-v)**2 >= spacing**2 for u, v in holes), "过孔过近")
            add(n, 0, _shape((x, y, x, y)), d, "via")
            holes.append((x, y))
        _connected(s, row)


def reroute(spec):
    engine, removed = _validate(spec)
    result = _run(engine)
    complete = not result["failed"]
    routes = result["routes"] if complete else []
    if complete:
        order = {n: i for i, (n, _) in enumerate(engine["jobs"])}
        routes.sort(key=lambda row: order[row["name"]])
        _verify(engine, routes)
    return dict(mode="offline", unit="um", status="review_required" if complete else "rejected",
                input_sha256=digest(spec), release_allowed=False, reserved=result["reserved"],
                failed=result["failed"], history=result["history"],
                remove=removed if complete else [], routes=routes)
