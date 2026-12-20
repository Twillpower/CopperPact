"""Independent, offline copper, isolation and drilling checks in micrometres."""
from dataclasses import dataclass
from math import dist, hypot

from .contract import digest, fields, string


_RULES = """
width clearance edge smd_size smd_gap via_drill via_ring pth_drill pth_ring
via_track pth_track via_pad via_gap hole_gap npth_drill npth_gap isolation
""".split()
_FIELDS = {
    "pads": "id net domain layer box drill",
    "lines": "id net layer start end width",
    "vias": "id net center diameter drill",
    "copper": "id net layer box",
    "holes": "id center drill",
}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _dimension(n, minimum=1):
    _require(type(n) is int and minimum <= n <= 100_000_000, "尺寸或规则值无效")
    return n


def _coords(values, count):
    _require(type(values) is list and len(values) == count, "坐标格式无效")
    return tuple(_dimension(v, -100_000_000) for v in values)


def _margin(inner, outer):
    return min(inner[0] - outer[0], inner[1] - outer[1],
               outer[2] - inner[2], outer[3] - inner[3])


def _box(values, board=None):
    box = _coords(values, 4)
    _require(box[0] < box[2] and box[1] < box[3], "矩形退化")
    _require(board is None or _margin(box, board) >= 0, "区域超出板框")
    return box


def _box_gap(a, b):
    return hypot(max(a[0] - b[2], b[0] - a[2], 0),
                 max(a[1] - b[3], b[1] - a[3], 0))


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _point_line(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    dot = (p[0] - a[0]) * dx + (p[1] - a[1]) * dy
    if dot <= 0:
        return dist(p, a)
    if dot >= dx * dx + dy * dy:
        return dist(p, b)
    return abs(_cross(a, b, p)) / hypot(dx, dy)


def _line_gap(a, b, c, d):
    # Proper crossings have no closest endpoint. The distance calculation
    # also catches endpoint contact, collinear overlap and point segments.
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0
    return min(_point_line(a, c, d), _point_line(b, c, d),
               _point_line(c, a, b), _point_line(d, a, b))


@dataclass(frozen=True)
class _Feature:
    name: str
    kind: str
    net: str | None
    domain: str | None
    layer: str
    bounds: tuple
    drill: int = 0
    # Rectangles have no axis. A circle has a zero-length axis.
    axis: tuple | None = None
    radius: float = 0

    def center(self):
        l, b, r, t = self.bounds
        return (l + r) / 2, (b + t) / 2


def _to_box(feature, box):
    if not feature.axis:
        return _box_gap(feature.bounds, box)
    a, b = feature.axis
    l, y, r, t = box
    if any(l <= x <= r and y <= v <= t for x, v in (a, b)):
        return -feature.radius
    corners = [(l, y), (r, y), (r, t), (l, t)]
    return min(_line_gap(a, b, p, q) for p, q in zip(corners, corners[1:] + corners[:1])) - feature.radius


def _distance(a, b):
    if not a.axis:
        return _to_box(b, a.bounds)
    if not b.axis:
        return _to_box(a, b.bounds)
    return _line_gap(*a.axis, *b.axis) - a.radius - b.radius


def _feature(row, table, spec):
    fields(row, _FIELDS[table].split())
    name, net, layer = row["id"], row.get("net"), row.get("layer", "*")
    string(name)
    string(layer)
    domain = None
    if "net" in row and not (table == "pads" and net is None):
        string(net)
        _require(net in spec["nets"], "未知网络 " + net)
        domain = spec["nets"][net]
    drill = 0
    if "drill" in row:
        drill = _dimension(row["drill"], 0 if table == "pads" else 1)
    if table == "pads":
        given = row["domain"]
        string(given)
        _require(given == spec["background"] or given in spec["zones"], "焊盘域未知")
        _require(net is None or domain == given, "焊盘与网络域冲突 " + name)
        domain = given
    _require(layer == "*" if drill else layer in spec["layers"], "孔或铜层设置不符 " + name)
    if "box" in row:
        kind = ("pth" if drill else "smd") if table == "pads" else "copper"
        return _Feature(name, kind, net, domain, layer, _box(row["box"]), drill)
    if table == "lines":
        a, b = _coords(row["start"], 2), _coords(row["end"], 2)
        _require(a != b, "零长度线段")
        radius, kind = _dimension(row["width"]) / 2, "line"
    else:
        a = b = _coords(row["center"], 2)
        radius = _dimension(row.get("diameter", drill)) / 2
        kind = "via" if table == "vias" else "npth"
    bounds = (min(a[0], b[0]) - radius, min(a[1], b[1]) - radius,
              max(a[0], b[0]) + radius, max(a[1], b[1]) + radius)
    return _Feature(name, kind, net, domain, layer, bounds, drill, (a, b), radius)


def _validate(spec):
    fields(spec, "unit board layers source minimums rules background zones nets keepouts".split()
           + list(_FIELDS) + (["mask"] if type(spec) is dict and "mask" in spec else []))
    _require(spec["unit"] == "um", "需要微米坐标")
    string(spec["source"])
    board = _box(spec["board"])
    layers = spec["layers"]
    _require(type(layers) is list and 2 <= len(layers) <= 64, "铜层数无效")
    for layer in layers:
        string(layer)
    _require("*" not in layers and len(set(layers)) == len(layers), "铜层名冲突")
    fields(spec["minimums"], _RULES)
    fields(spec["rules"], _RULES)
    for k in _RULES:
        _require(_dimension(spec["rules"][k]) >= _dimension(spec["minimums"][k]),
                 "低于工艺下限 " + k)
    string(spec["background"])
    zones = spec["zones"]
    _require(type(zones) is dict and len(zones) <= 128 and spec["background"] not in zones,
             "分区配置无效")
    checked = []
    for name, values in zones.items():
        string(name)
        box = _box(values, board)
        _require(all(_box_gap(box, z) > 0 for z in checked), "分区相交")
        checked.append(box)
    _require(type(spec["nets"]) is dict and spec["nets"], "需要网络域表")
    for net, domain in spec["nets"].items():
        string(net)
        string(domain)
        _require(domain == spec["background"] or domain in zones, "网络域未知")
    blocks = spec["keepouts"]
    _require(type(blocks) is list and len(blocks) <= 128 and (blocks or not zones), "禁区配置无效")
    for box in blocks:
        _box(box, board)
    items = []
    for table in _FIELDS:
        rows = spec[table]
        _require(type(rows) is list and len(items) + len(rows) <= 20000, "几何表无效")
        items.extend(_feature(row, table, spec) for row in rows)
    _require(len({f.name for f in items}) == len(items), "重复几何标识")
    _require({p["net"] for p in spec["pads"] if p["net"] is not None} == set(spec["nets"]),
             "网络表和焊盘不匹配")
    return items


def _pairs(items, reach):
    active = []
    for a in sorted(items, key=lambda f: f.bounds[0]):
        active = [b for b in active if b.bounds[2] + reach >= a.bounds[0]]
        for b in active:
            if _box_gap(a.bounds, b.bounds) <= reach:
                yield a, b
        active.append(a)


def _pair(a, b, check):
    if a.drill and b.drill:
        key = "via_gap" if a.kind == b.kind == "via" else "hole_gap"
        check(key, dist(a.center(), b.center()) - (a.drill + b.drill) / 2, a, b)
    if "npth" in (a.kind, b.kind):
        if a.kind != b.kind:
            check("npth_gap", _distance(a, b), a, b)
        return
    if a.domain != b.domain:
        check("isolation", _distance(a, b), a, b)
    if a.layer != b.layer and "*" not in (a.layer, b.layer):
        return
    if a.kind == "via":
        a, b = b, a
    if b.kind == "via" and a.kind in ("smd", "pth"):
        x, y = b.center()
        check("via_pad", _box_gap((x, y, x, y), a.bounds) - b.drill / 2, a, b)
    if a.net is not None and a.net == b.net:
        return
    gap = _distance(a, b)
    check("clearance", gap, a, b)
    if a.kind == b.kind == "smd":
        check("smd_gap", gap, a, b)
    if a.kind == "line":
        a, b = b, a
    if a.drill and b.kind == "line":
        check(a.kind + "_track", _point_line(a.center(), *b.axis) - a.drill / 2 - b.radius, a, b)


def _openings(spec, items, violations):
    """Per-pad growth of outer SMD openings, including same-net webs."""
    mask = spec["mask"]
    keys = ("source", "expansion", "min_web", "min_track")
    optional = tuple(k for k in ("overrides", "radii") if type(mask) is dict and k in mask)
    fields(mask, keys + optional)
    override = mask.get("overrides", {})
    radii = mask.get("radii", {})
    pads = {o.name for o in items if o.kind == "smd"}
    _require(type(radii) is dict and radii.keys() <= pads, "圆角需要已知贴片焊盘")
    _require(type(override) is dict and override.keys() <= pads, "开窗覆盖需要已知贴片焊盘")
    string(mask["source"])
    default = _dimension(mask["expansion"], 0)
    limits = dict(mask_web=_dimension(mask["min_web"]), mask_track=_dimension(mask["min_track"]))
    closest = dict.fromkeys(limits)
    outer = (spec["layers"][0], spec["layers"][-1])
    shapes, cores = [], {}
    for obj in items:
        if obj.kind == "smd":
            _require(obj.layer in outer, "贴片开窗须在外层")
            l, b, r, t = obj.bounds
            grow = _dimension(override.get(obj.name, default), 0)
            radius = _dimension(radii.get(obj.name, 0), 0)
            _require(radius <= grow, "圆角超过外扩量")
            box = (l-grow, b-grow, r+grow, t+grow)
            shapes.append(_Feature(obj.name, obj.kind, obj.net, obj.domain, obj.layer, box, 0))
            if radius:
                base = (box[0]+radius, box[1]+radius, box[2]-radius, box[3]-radius)
                cores[obj.name] = _Feature(obj.name, obj.kind, obj.net, obj.domain, obj.layer, base)
        elif obj.kind == "line" and obj.layer in outer:
            shapes.append(obj)
    # Bound the sweep with the largest distance at which the caller needs
    # evidence. Unexamined remote pairs must not be reported as minima.
    for a, b in _pairs(shapes, max(limits.values())):
        if a.layer != b.layer:
            continue
        if a.kind == b.kind == "smd":
            rule = "mask_web"
        elif a.kind != b.kind and a.net != b.net:
            rule = "mask_track"
        else:
            continue
        # Sweep the full bounds. Only the narrow-phase test uses the inner boxes.
        distance = (_distance(cores.get(a.name, a), cores.get(b.name, b))
                    - radii.get(a.name, 0) - radii.get(b.name, 0))
        if distance > limits[rule]:
            continue
        ids = [a.name, b.name]
        if closest[rule] is None or closest[rule]["actual"] > distance:
            closest[rule] = dict(ids=ids, actual=distance)
        if distance < limits[rule]:
            violations.append(dict(rule=rule, ids=ids, actual=round(distance, 6), required=limits[rule]))
    return dict(source=mask["source"], expansion=default, limits=limits, at_or_below_limit=closest)


def check_rules(spec):
    """Inspect only declared geometry. Never authorize release or EDA writes."""
    items = _validate(spec)
    rules, zones = spec["rules"], spec["zones"]
    violations = []

    def check(key, actual, *objects):
        required = rules.get(key, 0)
        if actual < required:
            violations.append(dict(rule=key, ids=[obj.name for obj in objects],
                                   actual=round(actual, 6), required=required))

    for obj in items:
        box = obj.bounds
        check("edge", _margin(box, spec["board"]), obj)
        if obj.drill:
            check(obj.kind + "_drill", obj.drill, obj)
        if obj.kind == "npth":
            continue
        size = min(box[2] - box[0], box[3] - box[1])
        if obj.drill:
            check(obj.kind + "_ring", (size - obj.drill) / 2, obj)
        elif obj.kind == "smd":
            check("smd_size", size, obj)
        elif obj.kind == "line":
            check("width", obj.radius * 2, obj)
        if obj.domain in zones:
            check("outside_domain", _margin(box, zones[obj.domain]), obj)
        elif any(_to_box(obj, z) <= 0 for z in zones.values()):
            violations.append(dict(rule="foreign_domain", ids=[obj.name]))
        for i, block in enumerate(spec["keepouts"]):
            if _to_box(obj, block) <= 0:
                violations.append(dict(rule="keepout", ids=[obj.name], index=i))
    for a, b in _pairs(items, max(rules.values())):
        _pair(a, b, check)
    extra = {}
    if "mask" in spec:
        extra["mask"] = _openings(spec, items, violations)
    return dict(mode="offline", unit="um", source_sha256=digest(spec), **extra,
                status="rejected" if violations else "review_required", release_allowed=False,
                counts={k: len(spec[k]) for k in _FIELDS}, violations=violations)
