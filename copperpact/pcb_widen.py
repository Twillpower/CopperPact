"""Offline, grant-limited width changes for existing straight copper segments."""
from math import gcd, isqrt
import re

from .contract import digest, fields, string
from .pcb_rules import (_box_gap, _dimension, _distance, _feature, _margin,
                        _pair, _require, _to_box, _validate)


def _jobs(spec, lines):
    grants = {}
    _require(type(spec["authority"]) is list, "需要逐线归属")
    for grant in spec["authority"]:
        fields(grant, ("id", "generated_sha256", "locked"))
        key, sha = grant["id"], grant["generated_sha256"]
        string(key)
        string(sha)
        _require(key in lines and key not in grants and type(grant["locked"]) is bool
                 and re.fullmatch("[0-9a-f]{64}", sha), "无效或重复的归属记录")
        grants[key] = grant
    jobs = spec["jobs"]
    _require(type(jobs) is list and jobs, "需要加宽请求")
    seen = set()
    for job in jobs:
        _require(type(job) is list and len(job) in (2, 3), "无效加宽请求")
        key, widths = job[:2]
        minimum = _dimension(job[2]) if len(job) == 3 else None
        string(key)
        _require(key in lines and key not in seen, "未知或重复的线段")
        seen.add(key)
        old = lines[key]
        _require(type(widths) is list and widths and all(
            _dimension(w) > old["width"] and w >= spec["board"]["rules"]["width"]
            for w in widths) and widths == sorted(set(widths), reverse=True), "无效加宽档位")
        grant = grants.get(key)
        reason = None
        if grant is None:
            reason = "unowned"
        elif grant["locked"]:
            reason = "locked"
        elif grant["generated_sha256"] != digest(old):
            reason = "edited"
        yield key, widths, reason, minimum


def _sections(line, minimum):
    """Split at exact lattice points, with at least minimum distance between cuts."""
    x, y = line["start"]
    dx, dy = line["end"][0] - x, line["end"][1] - y
    steps = gcd(dx, dy)
    length = isqrt(dx*dx + dy*dy)
    if minimum is None or length < 2 * minimum or steps == 1:
        yield line
        return
    ux, uy = dx // steps, dy // steps
    # Smallest integer step count with squared distance >= minimum**2.
    stride = isqrt((minimum**2 - 1) // (ux*ux + uy*uy)) + 1
    count = max(1, min(256, steps // stride))
    start = list(line["start"])
    for i in range(1, count + 1):
        stop = i * steps // count
        end = [x + ux*stop, y + uy*stop]
        yield dict(line, start=start, end=end)
        start = end


def _blocked(board, old, trial, nearby, margin):
    rules = board["rules"]
    if _margin(trial.bounds, board["board"]) < rules["edge"] + margin:
        return "edge"
    if any(_to_box(trial, box) <= margin for box in board["keepouts"]):
        return "keepout"
    for domain, box in board["zones"].items():
        if trial.domain == domain:
            if _margin(trial.bounds, box) < margin:
                return "outside_domain"
        elif _to_box(trial, box) <= margin:
            return "foreign_domain"

    violations = []

    def check(rule, gap, a, b):
        if gap < rules[rule] + margin:
            violations.append(rule)

    for other in nearby:
        _pair(trial, other, check)
        if violations:
            return violations[0]
        if other.net != trial.net or other.layer not in ("*", trial.layer):
            continue
        # Do not bridge another same-net branch, e.g. across a sensing point.
        if _distance(old, other) > 0:
            if _distance(trial, other) <= margin:
                return "new_contact"
        elif other.kind in ("smd", "pth"):
            x, y, right, top = other.bounds
            if trial.radius * 2 > min(right - x, top - y):
                return "pad_width"
    return None


def widen(spec):
    """Try approved widths in order without editing the supplied board."""
    fields(spec, ("board", "authority", "source_sha256", "jobs", "margin"))
    board = spec["board"]
    margin = _dimension(spec["margin"], 0)
    objects = {obj.name: obj for obj in _validate(board)}
    for obj in objects.values():
        if obj.kind in ("via", "pth"):
            x, y, right, top = obj.bounds
            _require(min(right - x, top - y) >= obj.drill,
                     "孔径超出铜外廓 " + obj.name)
    lines = {line["id"]: line for line in board["lines"]}
    source = digest(dict(board=board, authority=spec["authority"]))
    _require(source == spec["source_sha256"], "板快照或归属已经变化")
    reach = max(board["rules"].values()) + margin
    changes, retained = [], []
    for key, widths, reason, minimum in _jobs(spec, lines):
        row = lines[key]
        info = dict(id=key, net=row["net"], before=row["width"])
        if reason:
            retained.append(dict(info, reason=reason))
            continue
        bound = _feature(dict(row, width=widths[0]), "lines", board).bounds
        nearby = [obj for obj in objects.values() if obj.name != key
                  and _box_gap(bound, obj.bounds) <= reach]
        pieces = []
        for section in _sections(row, minimum):
            original = _feature(section, "lines", board)
            width = row["width"]
            for candidate in widths:
                trial = _feature(dict(section, width=candidate), "lines", board)
                reason = _blocked(board, original, trial, nearby, margin)
                if not reason:
                    width = candidate
                    break
            if pieces and pieces[-1]["width"] == width:
                pieces[-1]["end"] = section["end"]
            else:
                pieces.append(dict(start=section["start"], end=section["end"], width=width))
        if len(pieces) == 1 and pieces[0]["width"] == row["width"]:
            retained.append(dict(info, reason=reason))
            continue
        del objects[key]
        _require(len(objects) + len(pieces) <= 20000, "加宽后对象过多")
        for index, part in enumerate(pieces):
            objects[key, index] = _feature(dict(row, **part), "lines", board)
        if len(pieces) == 1:
            changes.append(dict(info, after=pieces[0]["width"]))
        else:
            changes.append(dict(info, pieces=pieces))
    return dict(mode="preview", status="review_required", release_allowed=False,
                input_sha256=digest(spec), source_sha256=source, unit="um",
                changes=changes, retained=retained)
