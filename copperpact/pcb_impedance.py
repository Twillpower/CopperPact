"""Offline comparison of uniform coated microstrip cross sections."""

import os
from pathlib import Path
import shutil
import subprocess

from .contract import canonical, decode, digest, fields


def _check(value, message="截面参数无效或超出计算范围"):
    if not value:
        raise ValueError(message)


def _number(value, low, high):
    _check(type(value) in (int, float) and low <= value <= high)


def _validate(s):
    fields(s, ("unit", "mode", "height", "copper", "er", "coating", "target", "tolerance_pct",
               "min_width", "min_gap", "continuous_reference", "candidates"))
    _check(s["unit"] == "um" and s["mode"] in ("single", "differential")
           and type(s["continuous_reference"]) is bool)
    h = s["height"]
    _number(h, 10, 5000)
    _number(s["er"], 1, 15)
    _number(s["copper"], 0, h)
    _number(s["target"], 1, 500)
    _number(s["tolerance_pct"], 0, 30)
    _number(s["min_width"], 1, 5000)
    _number(s["min_gap"], 1, 5000)
    coat = s["coating"]
    _check(type(coat) is list and len(coat) == 4)
    _number(coat[3], 1, 15)
    for value in coat[:3]:
        _number(value, 0, h)
    # Avoid nearly coincident mesh boundaries that are indistinguishable
    # after normalization. Coincident material boundaries are legal.
    top = s["copper"] + coat[1]
    heights = sorted({0, s["copper"], top, coat[0], coat[2]})
    _check(all(b-a >= h/1000 for a, b in zip(heights, heights[1:])), "材料边界过近")
    cases = s["candidates"]
    _check(type(cases) is list and 1 <= len(cases) <= 24)
    for row in cases:
        _check(type(row) is list and len(row) == 2)
        _number(row[0], h/20, 10*h)
        if s["mode"] == "single":
            _number(row[1], 0, 0)
        else:
            _number(row[1], h/20, 10*h)


def _solve(spec):
    node = shutil.which("node")
    if not node:
        raise ValueError("截面预览需要 Node.js 22 或更高版本")
    try:
        result = subprocess.run([node, "--no-addons", str(Path(__file__).with_name("section.js"))],
                                input=canonical(spec).encode(), capture_output=True, timeout=90,
                                env={k: v for k, v in os.environ.items()
                                     if k.upper() not in ("NODE_OPTIONS", "NODE_PATH")})
    except subprocess.TimeoutExpired as exc:
        raise ValueError("截面求解超时") from exc
    _check(result.returncode == 0, "截面求解失败或未收敛")
    rows = decode(result.stdout.decode("utf8")).get("rows")
    _check(type(rows) is list and len(rows) == len(spec["candidates"]))
    for row in rows:
        _check(type(row) is list and len(row) == 2)
        for sample in row:
            fields(sample, ("ohm", "effective"))
            _number(sample["ohm"], 0.01, 5000)
            _number(sample["effective"], 0.999, max(spec["er"], spec["coating"][3])+0.001)
    return rows


def impedance(spec):
    """Screen ideal sections only. A passing result always requires fab review."""
    _validate(spec)
    target = spec["target"]
    limit = target*spec["tolerance_pct"]/100
    sections = []
    for (width, gap), (a, b) in zip(spec["candidates"], _solve(spec)):
        value = b["ohm"]
        delta = abs(value-a["ohm"])
        reasons = []
        if width < spec["min_width"] or (gap and gap < spec["min_gap"]):
            reasons.append("fabrication")
        if not spec["continuous_reference"]:
            reasons.append("reference")
        if delta > value*0.02:
            reasons.append("mesh")
        if max(abs(x["ohm"]-target) for x in (a, b)) > limit:
            reasons.append("target")
        sections.append(dict(width=width, gap=gap, ideal_ohm=round(value, 4),
                             effective_er=round(b["effective"], 5), coarse_ohm=round(a["ohm"], 4),
                             mesh_delta_pct=round(100*delta/value, 4), blockers=reasons))
    usable = [r for r in sections if not r["blockers"]]
    return dict(mode="offline", unit="um", input_sha256=digest(spec), sections=sections,
                target_ohm=target, tolerance_pct=spec["tolerance_pct"], release_allowed=False,
                status="review_required" if usable else "rejected")
