"""Read-only manufacturing candidates. No project data or editor access."""

from math import dist

from .contract import digest, fields, string
from .pcb_rules import _box, _coords, _dimension, _openings, _require, _validate


def _sizes(values, minimum=1, cap=64):
    _require(type(values) is list and 0 < len(values) <= cap, "候选数量无效")
    return sorted({_dimension(x, minimum) for x in values})


def plan_mask(board, request):
    fields(request, ("board_sha256", "groups", "choices", "guard"))
    items = _validate(board)
    sha = digest(board)
    _require(sha == request["board_sha256"] and "mask" in board, "缺少开窗数据或基线已变化")
    mask = board["mask"]
    _openings(board, items, [])
    values = {p.name: mask.get("overrides", {}).get(p.name, mask["expansion"])
              for p in items if p.kind == "smd"}
    owners = {}
    groups = request["groups"]
    _require(type(groups) is list and len(groups) <= len(values), "授权组无效")
    for i, group in enumerate(groups):
        _require(type(group) is list and 0 < len(group) <= len(values), "授权组为空或过大")
        for key in group:
            _require(type(key) is str and key in values and key not in owners, "不明或重复授权")
            owners[key] = i
    guard = _dimension(request["guard"], 0)
    limits = dict(mask, min_web=mask["min_web"]+guard, min_track=mask["min_track"]+guard)

    def screen(changes):
        errors = []
        effective = dict(mask.get("overrides", {}), **changes)
        _openings(dict(board, mask=dict(limits, overrides=effective)), items, errors)
        return errors

    before = screen({})
    affected = {owners[q] for e in before for q in e["ids"] if q in owners}
    keys = sorted(q for i in affected for q in groups[i])
    result = dict(mode="offline", status="rejected", release_allowed=False, unit="um",
                  board_sha256=sha, request_sha256=digest(request), changes={},
                  before=before, unresolved=before)
    for size in reversed(_sizes(request["choices"], 0, 16)):
        edits = {q: size for q in keys if values[q] > size}
        failures = screen(edits)
        if not failures:
            result.update(status="review_required", changes=edits, unresolved=[])
            break
    return result


def detours(start, end, offsets, budget):
    """Offer parallel runs with two 45-degree transitions and fixed endpoints."""
    x, y = _coords(start, 2)
    u, v = _coords(end, 2)
    _dimension(budget, 0)
    length = max(abs(u-x), abs(v-y))
    _require(length and (x == u or y == v or abs(u-x) == abs(v-y)), "直段方向无效")
    dx, dy = (u-x)//length, (v-y)//length
    paths = []
    for step in _sizes(offsets):
        if 2*step >= length:
            continue
        for sign in (-1, 1):
            a, b = -dy*step*sign, dx*step*sign
            path = [[x, y], [x+a+dx*step, y+b+dy*step],
                    [u+a-dx*step, v+b-dy*step], [u, v]]
            if sum(dist(p, q) for p, q in zip(path, path[1:])) <= dist(start, end)+budget:
                paths.append(path)
    return paths


def neck_window(minimum, widths, losses):
    required = _dimension(minimum) + max(_sizes(losses, 0, 20000))
    eligible = [w for w in _sizes(widths) if w >= required]
    return dict(status="review_required" if eligible else "rejected", release_allowed=False,
                unit="um", minimum_width=required, candidates=eligible)

def compare_lands(reference, observed):
    """Compare registered rectangular copper lands, without process exemptions."""
    def table(data, extra):
        fields(data, ("unit", "source", "lands") + extra)
        string(data["source"])
        rows = data["lands"]
        _require(data["unit"] == "um" and type(rows) is list and 0 < len(rows) <= 20000,
                 "焊盘输入无效")
        boxes = {}
        for row in rows:
            _require(type(row) is list and len(row) == 5, "焊盘格式无效")
            string(row[0])
            _require(row[0] not in boxes, "端子重复")
            boxes[row[0]] = _box(row[1:])
        return boxes

    expected = table(reference, ("tolerance",))
    actual = table(observed, ())
    tol = _dimension(reference["tolerance"], 0)
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    differences = {}
    for pin in sorted(expected.keys() & actual.keys()):
        delta = [x-y for x, y in zip(actual[pin], expected[pin])]
        if max(map(abs, delta)) > tol:
            differences[pin] = delta
    return dict(mode="offline", unit="um", reference_sha256=digest(reference),
                observed_sha256=digest(observed), missing=missing, extra=extra,
                differences=differences, release_allowed=False,
                status="rejected" if missing or extra or differences else "review_required")

def compare_reference(before, after):
    """Reject local regressions even if the board-wide exposure decreases."""
    _require(type(before) is dict and type(after) is dict and 0 < len(before) <= 20000
             and before.keys() == after.keys(), "参考面测量网络集合不一致")
    metrics = ("gap_um", "crossings", "flags")
    regressions = {}
    for net in before:
        string(net)
        for table in (before, after):
            fields(table[net], metrics)
            for value in table[net].values():
                _dimension(value, 0)
        worse = [k for k in metrics if after[net][k] > before[net][k]]
        if worse:
            regressions[net] = worse
    return dict(mode="offline", status="rejected" if regressions else "review_required",
                release_allowed=False, regressions=regressions, before_sha256=digest(before),
                after_sha256=digest(after))
