"""Screen fixed-centre trace sections and external return connections."""
from math import isfinite
from .pcb_impedance import impedance


def _positive(value, allow_zero=False):
    if (type(value) not in (int, float) or not 0 <= value <= 1e8
            or not isfinite(value) or (not allow_zero and not value)):
        raise ValueError("invalid dimension")
    return value


def select_width(profile, widths, pitches, ceiling):
    """One width across every registered equal-width parallel section."""
    if not isinstance(profile, dict) or "candidates" in profile:
        raise ValueError("provide the section parameters without candidates")
    if not all(type(seq) is list and seq for seq in (widths, pitches)):
        raise ValueError("missing widths or pitches")
    _positive(ceiling)
    single = profile.get("mode") == "single"
    spans = sorted({_positive(p, single) for p in pitches})
    if single and spans != [0]:
        raise ValueError("single-ended sections use zero pitch")
    choices = sorted({_positive(w) for w in widths})
    if len(choices) * len(spans) > 192:
        raise ValueError("too many section combinations")
    rows = {}
    for width in choices:
        gaps = [0] if single else [round(p - width, 6) for p in spans]
        if width > ceiling or (not single and min(gaps) <= 0):
            continue
        rows[width] = [[width, gap] for gap in gaps]
    if not rows:
        raise ValueError("no geometrically admissible candidate")
    candidates = [case for group in rows.values() for case in group]
    observations = []
    for index in range(0, len(candidates), 24):
        result = impedance(dict(profile, candidates=candidates[index:index + 24]))
        observations.extend(result["sections"])
    feasible, reports = [], []
    for index, width in enumerate(rows):
        group = observations[index * len(spans):(index + 1) * len(spans)]
        worst = max(abs(s["ideal_ohm"] - profile["target"]) for s in group)
        issues = sorted({v for s in group for v in s["blockers"]})
        if not set(issues) - {"reference"}:
            feasible.append((worst, width))
        reports.append(dict(width=width, worst_ohm=round(worst, 5), issues=issues, sections=group))
    return dict(mode="offline", release_allowed=False, pitches=spans, reports=reports,
                status="review_required" if feasible else "rejected",
                width=min(feasible)[1] if feasible else None)


def select_corners(profile, widths, pitches, ceiling, corners):
    """Rank a common nominal width under specified process variations."""
    if not isinstance(corners, list) or not 1 <= len(corners) <= 12:
        raise ValueError("expected one to twelve process corners")
    for item in corners:
        if type(item) is not dict or set(item) != {"height", "copper", "er", "width_delta"}:
            raise ValueError("incomplete process corner")
        delta = item["width_delta"]
        if type(delta) not in (int, float) or not -1e8 <= delta <= 1e8:
            raise ValueError("invalid width variation")
    _positive(ceiling)
    if not isinstance(widths, list) or not isinstance(pitches, list) or not pitches:
        raise ValueError("missing widths or pitches")
    variations = [0] + [item["width_delta"] for item in corners]
    single = isinstance(profile, dict) and profile.get("mode") == "single"
    pitch = min(_positive(p, single) for p in pitches)
    allowed = [w for w in widths if _positive(w) + min(variations) > 0
               and w + max(variations) <= ceiling and (single or w + max(variations) < pitch)]
    nominal = select_width(profile, allowed, pitches, ceiling)
    choices = [row["width"] for row in nominal["reports"]]
    cases = [nominal]
    for item in corners:
        params = item.copy()
        delta = params.pop("width_delta")
        cases.append(select_width({**profile, **params}, [w + delta for w in choices],
                                  pitches, ceiling))
    reports, feasible = [], []
    for group in zip(*(case["reports"] for case in cases), strict=True):
        w = group[0]["width"]
        sections = [s for row in group for s in row["sections"]]
        worst = max(abs(s[k] - profile["target"]) for s in sections
                    for k in ("ideal_ohm", "coarse_ohm"))
        issues = sorted({v for row in group for v in row["issues"]})
        if not set(issues) - {"reference"}:
            feasible.append((worst, w))
        reports.append(dict(width=w, worst_ohm=round(worst, 5), issues=issues, cases=list(group)))
    return dict(mode="offline", release_allowed=False, pitches=nominal["pitches"], reports=reports,
                status="review_required" if feasible else "rejected",
                width=min(feasible)[1] if feasible else None)


def edge_returns(box, offset, pitch, inset, via, clearance):
    """Generate independent sites outside the edges of a rectangular land."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ValueError("expected rectangular bounds")
    if any(type(v) is not int or abs(v) > 100_000_000 for v in (*box, offset, pitch, inset, via, clearance)):
        raise ValueError("expected integer micrometres")
    if min(pitch, via) <= 0 or min(inset, clearance) < 0 or 2 * (offset - clearance) < via:
        raise ValueError("invalid offset, spacing or diameter")
    x, y, u, v = box
    if x >= u or y >= v or max(u-x, v-y) // pitch > 10000:
        raise ValueError("invalid bounds or excessive site count")
    result = []
    for a, b, fixed, direction, vertical in (
        (x, u, y, -1, False), (x, u, v, 1, False),
        (y, v, x, -1, True), (y, v, u, 1, True),
    ):
        count = (b - a - 2 * inset) // pitch + 1
        start = (a + b - (count - 1) * pitch) // 2
        for i in range(count):
            pos = start + i * pitch
            end = fixed + direction * offset
            result.append([[fixed, pos], [end, pos]] if vertical else [[pos, fixed], [pos, end]])
    return result
