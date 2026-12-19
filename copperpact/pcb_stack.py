"""Conservative scan-line model of solid inner planes and adjacent reference coverage."""
from itertools import combinations
from math import ceil, floor, hypot

from .contract import digest, fields, string
from .pcb_rules import _box, _box_gap, _coords, _dimension, _margin, _require


def _rows(rows, keys, limit):
    _require(type(rows) is list and len(rows) <= limit, "对象列表无效")
    out = {}
    for row in rows:
        fields(row, keys.split())
        string(row["id"])
        _require(row["id"] not in out, "对象标识重复")
        out[row["id"]] = row
    return out


def _strips(points, board):
    """Partition a simple orthogonal polygon at every vertex ordinate."""
    _require(type(points) is list and 4 <= len(points) <= 128, "铺铜轮廓点数无效")
    pts = [_coords(p, 2) for p in points]
    edges = []
    for (x, y), (u, v) in zip(pts, pts[1:] + pts[:1]):
        _require((x == u) != (y == v), "需要非退化直角边")
        edge = min(x, u), min(y, v), max(x, u), max(y, v)
        _require(_margin(edge, board) >= 0, "铺铜区域越界")
        edges.append(edge)
    for i, a in enumerate(edges):
        for j, b in enumerate(edges[:i]):
            if i - j in (1, len(edges) - 1):
                _require((a[0] == a[2]) != (b[0] == b[2]), "相邻边重叠或冗余")
            else:
                _require(_box_gap(a, b) > 0, "铺铜轮廓自相交")
    heights = sorted({p[1] for p in pts})
    for lo, hi in zip(heights, heights[1:]):
        xs = sorted(l for l, b, _, t in edges if b <= lo and t >= hi)
        for x, u in zip(xs[::2], xs[1::2]):
            yield x, lo, u, hi


def _mask(left, right):
    return ((1 << (right - left)) - 1) << left if right > left else 0


def _raster(boxes, board, step, height):
    x, y = board[:2]
    rows = [0] * height
    bands = {}
    for l, b, r, t in boxes:
        bands[b, t] = bands.get((b, t), 0) | _mask(ceil((l-x)/step), (r-x)//step)
    bottom, top = min(b for b, _ in bands), max(t for _, t in bands)
    # A row crossing a vertex must be fully inside both adjacent strips.
    for (b, t), bits in bands.items():
        for i in range((b-y)//step, ceil((t-y)/step)):
            if y + i*step < bottom or y + (i+1)*step > top:
                continue
            rows[i] = rows[i] & bits if y + i*step < b else bits
    return rows


def _components(rows):
    """Four-neighbour connectivity using horizontal runs, not point contacts."""
    parent, previous = [], []

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for bits in rows:
        current = []
        j = 0
        while bits:
            l = (bits & -bits).bit_length() - 1
            # The carry reaches the first clear bit of the former run.
            carry = bits + (1 << l)
            r = (bits ^ carry).bit_length() - 1
            bits &= carry
            label = len(parent)
            parent.append(label)
            current.append((l, r, label))
            while j < len(previous) and previous[j][1] <= l:
                j += 1
            for a, b, old in previous[j:]:
                if a >= r:
                    break
                parent[root(old)] = root(label)
        previous = current
    return sum(i == p for i, p in enumerate(parent))


def _neck_components(rows, size):
    # A cell in the eroded map represents a whole square copper window.
    if len(rows) < size:
        return 0
    narrow = []
    for bits in rows:
        result = bits
        for i in range(1, size):
            result &= bits >> i
        narrow.append(result)
    def windows():
        for i, bits in enumerate(narrow[:len(narrow)-size+1]):
            for other in narrow[i+1:i+size]:
                bits &= other
            yield bits
    return _components(windows())


def _rectangle(board, grid, x, y, radius):
    l, b, r, t = board
    return (_mask(max(0, floor((x-radius-l)/grid)), ceil((min(r, x+radius)-l)/grid)),
            range(max(0, floor((y-radius-b)/grid)), ceil((min(t, y+radius)-b)/grid)))


def _touches(rows, board, grid, hole):
    """Require a surviving cell centre strictly inside the circular pad."""
    x, y = hole["center"]
    radius = hole["diameter"] / 2
    bits, indexes = _rectangle(board, grid, x, y, radius)
    for i in indexes:
        candidates = rows[i] & bits
        while candidates:
            j = (candidates & -candidates).bit_length() - 1
            dx = board[0] + (j + .5)*grid - x
            dy = board[1] + (i + .5)*grid - y
            if hypot(dx, dy) < radius:
                return True
            candidates &= candidates - 1
    return False


def _plane(zone, boxes, spec, holes, height, issue):
    board, rules = spec["board"], spec["rules"]
    grid, name = rules["grid"], zone["id"]
    rows = _raster(boxes, board, grid, height)
    contacts = zone["contacts"]
    _require(type(contacts) is list and len(contacts) <= len(holes), "接入表无效")
    for key in contacts:
        string(key)
        _require(key in holes and holes[key]["net"] == zone["net"], "未知或异网接入孔")
    _require(len(set(contacts)) == len(contacts), "接入孔重复")
    for key, hole in holes.items():
        kind = hole["kind"]
        x, y = hole["center"]
        radius = hole["drill"] / 2
        if hole["net"] != zone["net"]:
            radius += rules[kind + "_gap"]
            if kind != "npth":
                radius = max(radius, hole["diameter"]/2 + rules["clearance"])
                if spec["domains"][hole["net"]] != spec["domains"][zone["net"]]:
                    gap = min(_box_gap((x, y, x, y), box) for box in boxes) - hole["diameter"]/2
                    if gap < rules["isolation"]:
                        issue("hole_isolation", name, key)
        bits, indexes = _rectangle(board, grid, x, y, radius)
        for i in indexes:
            rows[i] &= ~bits
    reached = []
    for key in contacts:
        hole = holes[key]
        x, y = hole["center"]
        if (any(l <= x <= r and b <= y <= t for l, b, r, t in boxes)
                and _touches(rows, board, grid, hole)):
            reached.append(key)
        else:
            issue("contact", name, key)
    count = _components(rows)
    neck = _neck_components(rows, ceil(rules["neck"]/grid))
    if not contacts:
        issue("no_contacts", name)
    if count != 1:
        issue("fragmented", name)
    if neck != 1:
        issue("neck", name)
    return rows, dict(cells=sum(r.bit_count() for r in rows), components=count,
                      neck_components=neck, touched=reached, expected=len(contacts))


def _covered(rows, line, board, grid):
    # Enclose every portion of the segment crossing a row, including end caps.
    x, y = line["start"]
    u, v = line["end"]
    if y > v:
        x, y, u, v = u, v, x, y
    d = line["width"]/2
    left, bottom, right, top = board
    if min(x, u)-d < left or max(x, u)+d > right or y-d < bottom or v+d > top:
        return False
    for i in range(floor((y-d-bottom)/grid), ceil((v+d-bottom)/grid)):
        if v == y:
            a, b = x, u
        else:
            lo, hi = bottom + i*grid - d, bottom + (i+1)*grid + d
            a = x + (u-x)*(max(lo, y)-y)/(v-y)
            b = x + (u-x)*(min(hi, v)-y)/(v-y)
        bits = _mask(floor((min(a,b)-d-left)/grid), ceil((max(a,b)+d-left)/grid))
        if rows[i] & bits != bits:
            return False
    return True


def _readback(spec, layers, violations):
    if "observed" not in spec:
        return "unverified"
    obs = spec["observed"]
    fields(obs, "layer_ids copper_nm dielectric_nm tolerance_nm".split())
    names = obs["layer_ids"]
    _require(type(names) is list and 2 <= len(names) <= 64, "回读层表无效")
    for name in names:
        string(name)
    _require(len(set(names)) == len(names), "回读层号重复")
    tolerance = _dimension(obs["tolerance_nm"], 0)
    targets = {"copper_nm": [v["copper_nm"] for v in layers.values()],
               "dielectric_nm": spec["dielectric_nm"]}
    _require(all(tolerance < min(ts) for ts in targets.values()), "叠层容差过大")
    if names != list(layers):
        violations.append(dict(rule="layer_order", expected=list(layers), actual=names))
    for key, expected in targets.items():
        values = obs[key]
        _require(type(values) is list and len(values) == len(names) - int(key == "dielectric_nm"),
                 "回读厚度数量不匹配")
        for i, actual in enumerate(values):
            _dimension(actual)
            if names == list(layers) and abs(actual - expected[i]) > tolerance:
                violations.append(dict(rule=key, index=i, expected=expected[i], actual=actual))
    return "mismatch" if violations else "matched"


def check_stack(spec):
    """Audit the requested stack and projected copper without EDA operations."""
    keys = "unit board source layers dielectric_nm rules domains keepouts holes zones references".split()
    fields(spec, keys + (["observed"] if type(spec) is dict and "observed" in spec else []))
    _require(spec["unit"] == "um", "需要微米坐标")
    board = _box(spec["board"])
    string(spec["source"])
    layers = _rows(spec["layers"], "id role copper_nm", 64)
    names = list(layers)
    _require(len(names) >= 3, "缺少内层")
    dielectric = spec["dielectric_nm"]
    _require(type(dielectric) is list and len(dielectric) == len(names)-1, "介质厚度缺失")
    for thickness in dielectric:
        _dimension(thickness)
    for name, layer in layers.items():
        roles = ("signal",) if name in (names[0], names[-1]) else ("return", "power")
        _require(layer["role"] in roles, "铜层用途与层序不匹配")
        _dimension(layer["copper_nm"])
    rules = spec["rules"]
    fields(rules, "grid edge clearance via_gap pth_gap npth_gap isolation neck".split())
    for value in rules.values():
        _dimension(value)
    grid = rules["grid"]
    _require(2*grid <= rules["neck"] <= 100*grid, "颈宽与栅格不兼容")
    width, height = (ceil((board[i+2]-board[i])/grid) for i in (0, 1))
    zones = _rows(spec["zones"], "id net layer points contacts", 64)
    _require(zones and max(width, height) <= 20000 and width*height*len(zones) <= 250_000_000,
             "铺铜区或栅格规模无效")
    domains = spec["domains"]
    _require(type(domains) is dict and domains, "缺少域表")
    for net, domain in domains.items():
        string(net)
        string(domain)
    blocks = spec["keepouts"]
    _require(type(blocks) is list and len(blocks) <= 128 and (blocks or len(set(domains.values())) == 1),
             "隔离禁区缺失或无效")
    for b in blocks:
        _box(b, board)
    holes = _rows(spec["holes"], "id net center drill diameter kind", 10000)
    violations = []
    physical_stack = _readback(spec, layers, violations)

    def issue(rule, *ids):
        violations.append(dict(rule=rule, ids=list(ids)))

    for hole in holes.values():
        x, y = _coords(hole["center"], 2)
        d, w = _dimension(hole["drill"]), _dimension(hole["diameter"])
        center = (x, y, x, y)
        _require(_margin(center, board) >= w/2, "孔超出板框")
        if _margin(center, board) - w/2 < rules["edge"]:
            issue("edge", hole["id"])
        if hole["kind"] == "npth":
            _require(hole["net"] is None and d == w, "非金属化孔参数无效")
        else:
            string(hole["net"])
            _require(hole["net"] in domains and d < w and hole["kind"] in ("via", "pth"),
                     "贯通孔参数无效")
            if any(_box_gap(center, b) <= w/2 for b in blocks):
                issue("keepout", hole["id"])
    if not any(layer["role"] == "return" for layer in layers.values()):
        issue("no_return_layer")
    for name in names[1:-1]:
        if not any(z["layer"] == name for z in zones.values()):
            issue("empty_layer", name)
    strips, maps, results = {}, {}, {}
    for name, zone in zones.items():
        string(zone["net"])
        _require(zone["net"] in domains and zone["layer"] in names[1:-1], "铺铜网络或层号无效")
        boxes = strips[name] = list(_strips(zone["points"], board))
        if any(_margin(box, board) < rules["edge"] for box in boxes):
            issue("edge", name)
        if any(_box_gap(box, block) == 0 for block in blocks for box in boxes):
            issue("keepout", name)
        maps[name], results[name] = _plane(zone, boxes, spec, holes, height, issue)
    for a, b in combinations(zones, 2):
        first, second = zones[a], zones[b]
        gap = min(_box_gap(x, y) for x in strips[a] for y in strips[b])
        if first["layer"] == second["layer"] and gap < rules["clearance"]:
            issue("zone_gap", a, b)
        if domains[first["net"]] != domains[second["net"]] and gap < rules["isolation"]:
            issue("isolation", a, b)
    references = _rows(spec["references"], "id layer net start end width zone", 20000)
    coverage = {}
    adjacent = {names[0]: names[1], names[-1]: names[-2]}
    for name, line in references.items():
        string(line["layer"])
        string(line["net"])
        _dimension(line["width"])
        _require(line["layer"] in adjacent and line["net"] in domains and
                 _coords(line["start"], 2) != _coords(line["end"], 2), "参考线段无效")
        focus = line["zone"]
        _require(focus is None or type(focus) is str and focus in zones, "未知参考区")
        matched = next((k for k, zone in zones.items() if (focus is None or k == focus)
                        and zone["layer"] == adjacent[line["layer"]]
                        and domains[zone["net"]] == domains[line["net"]]
                        and results[k]["components"] == 1 and _covered(maps[k], line, board, grid)), None)
        coverage[name] = matched
        if matched is None:
            issue("reference_gap", name)
    return dict(mode="offline", status="rejected" if violations else "review_required",
                release_allowed=False, source_sha256=digest(spec), zones=results,
                references=coverage, physical_stack=physical_stack, violations=violations)
