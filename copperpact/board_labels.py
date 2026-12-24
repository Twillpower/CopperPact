"""Plan horizontal top designators using only caller-supplied board geometry."""

import re


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _coords(values, size):
    _check(isinstance(values, (list, tuple)) and len(values) == size and
           all(type(v) is int for v in values), "板面坐标或尺寸须为整数微米")
    return tuple(values)


def _disk(values):
    x, y, d = _coords(values, 3)
    _check(d > 0, "孔或过孔外径无效")
    r = (d + 1) // 2
    return x - r, y - r, x + r, y + r


def _gap2(a, b):
    # Compare squared distances between the two closed rectangular envelopes.
    return max(0, a[0] - b[2], b[0] - a[2])**2 + max(0, a[1] - b[3], b[1] - a[3])**2


def _options(body, span, frame, bodies, obstacles):
    l, b, r, t = body
    rise = 1300
    x, y = (l + r - span) // 2, (b + t - rise) // 2
    # The furthest corner is at most one label diagonal plus the search budget
    # from the body. Include another budget for ownership and clearance checks.
    limit = (span + rise + 3000)**2
    other = [v for v in bodies if v != body and _gap2(v, body) <= limit]
    near = [v for v in obstacles if _gap2(v, body) <= limit] + other
    _, _, w, h = frame
    for cost in range(250, 1501, 50):
        for gap in range(250, cost + 1, 250):
            shift = cost - gap
            for s in ((-shift, shift) if shift else (0,)):
                for a, z in ((x+s, t+gap), (x+s, b-rise-gap), (r+gap, y+s), (l-span-gap, y+s)):
                    box = a, z, a+span, z+rise
                    if min(a, z, w-box[2], h-box[3]) < 200:
                        continue
                    if any(_gap2(box, v) < 200**2 for v in near):
                        continue
                    distance = _gap2(box, body)
                    if all(distance < _gap2(box, v) for v in other):
                        yield cost, box


def placement(board, items):
    """Bind native top-side component IDs to fixed poses and distinct nearby labels."""
    _check(isinstance(board, dict) and board.get("unit") == "um", "板面单位须为 um")
    frame = _coords(board.get("board"), 4)
    _check(frame[:2] == (0, 0) and min(frame[2:]) > 0, "需要左下原点矩形板")
    parts = board.get("parts")
    _check(type(parts) is list and parts and isinstance(items, dict), "器件表无效")
    bodies, identifiers = {}, set()
    for p in parts:
        ref = p.get("ref") if isinstance(p, dict) else None
        _check(type(ref) is str and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,31}", ref)
               and ref not in bodies and isinstance(items.get(ref), dict), "位号重复、缺失或无效")
        item = items[ref]
        uid = item.get("id")
        _check(type(uid) is str and uid.strip() and uid not in identifiers and
               item.get("ref", ref) == ref, "原生器件标识无效 " + ref)
        identifiers.add(uid)
        angle = p.get("rotation")
        _check(type(angle) is int and angle in (0, 90, 180, 270) and
               p.get("side", "Top") == "Top" and type(p.get("layer", 1)) is int and
               p.get("layer", 1) == 1, "仅支持顶面直角器件 " + ref)
        _coords(p.get("at"), 2)
        bodies[ref] = _coords(p.get("box"), 4)
    _check(bodies.keys() == items.keys() and len(set(bodies.values())) == len(parts),
           "器件集合不一致或外框重复")

    holes, vias, zones = (board.get("holes", {}), board.get("vias", []), board.get("keepouts", []))
    _check(isinstance(holes, dict) and type(vias) is list and type(zones) is list, "孔或禁区格式无效")
    obstacles = [_coords(v, 4) for v in zones] + [_disk(v) for v in holes.values()]
    for via in vias:
        _check(isinstance(via, (list, tuple)) and len(via) == 5, "过孔格式无效")
        obstacles.append(_disk(via[1:4]))
    for l, b, r, t in [*bodies.values(), *obstacles]:
        _check(0 <= l < r <= frame[2] and 0 <= b < t <= frame[3], "器件或障碍物超出板框")

    choices = {ref: list(_options(box, 1100*len(ref)+180, frame, bodies.values(), obstacles))
               for ref, box in bodies.items()}
    placed = {}
    # Stable ordering retains the caller's order for equally constrained parts.
    for ref in sorted(choices, key=lambda k: sum(c <= 1000 for c, _ in choices[k])):
        for _, box in choices[ref]:
            if all(_gap2(box, used) >= 200**2 for used in placed.values()):
                placed[ref] = box
                break
        else:
            raise ValueError("位号空间不足 " + ref)

    # Left-bottom text origins include half the 7 mil stroke inside the envelope.
    return [[items[ref]["id"], ref, *p["at"], placed[ref][0]+90, placed[ref][1]+90,
             42, 7, p["rotation"]] for ref, p in zip(bodies, parts)]
