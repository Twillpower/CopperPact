"""Opt-in coupled routes and static, overlapping reference copper for two-layer boards."""

from . import board_pair, board_plane, pcb_batch
from .contract import digest
from .sheet import ensure


def enabled(rules):
    return "pairs" in rules or "plane" in rules


def batch(trial, rules, *, quota=None):
    """Both router passes see the same reserved pairs. Never route either member alone."""
    options = {} if quota is None else {"_quota": quota}
    if "pairs" not in rules:
        return pcb_batch.batch(trial, **options)
    pads = trial["pads"]
    seed = board_pair.propose(pads, rules)
    board_pair.verify(pads, rules, seed, [])
    owners = {row[0] for row in seed}
    groups = [[row[0] for row in pads if row[1] == name] for name in sorted(owners)]
    fixed = dict(trial, lines=seed, connected=groups)
    # The batch router emits only incremental geometry.
    result = pcb_batch.batch(fixed, **options)
    result["lines"] = seed + result["lines"]
    return result


def review(routing, rules, lines, vias, strips):
    evidence = {}
    if "pairs" in rules:
        evidence["pairs"] = board_pair.verify(routing["pads"], rules, lines, vias)
    if "plane" in rules:
        evidence["plane"] = board_plane.verify(routing, rules, lines, vias, strips,
                                               corridors=evidence.get("pairs"))
    return evidence


def finish(board, routing):
    """The prefix is routed copper. Every additional band must be accounted for."""
    rules = board["rules"]
    if not enabled(rules):
        return
    lines, vias = board["lines"], board["vias"]
    strips = board_plane.propose(routing, rules, lines, vias) if "plane" in rules else []
    board["routing_review"] = review(routing, rules, lines, vias, strips)
    board["keepouts"] = routing["keepouts"]
    board["lines"] = lines + strips


def verify(board, routing):
    """Check physical evidence before comparing to the authorized deterministic sweep."""
    rules, lines, vias = board["rules"], board["lines"], board["vias"]
    if not enabled(rules):
        ensure("routing_review" not in board, "存在未声明的布线复核记录")
        return lines
    record = board.get("routing_review")
    ensure(type(record) is dict and digest(board.get("keepouts")) == digest(routing["keepouts"]),
           "缺少布线复核记录或禁区不符")
    if "plane" in rules:
        plane = record.get("plane")
        count = plane.get("strips") if type(plane) is dict else None
        ensure(type(count) is int and 2 <= count <= 1000 and count < len(lines), "参考铜带数量不符")
        lines, strips = lines[:-count], lines[-count:]
    else:
        strips = []
    actual = review(routing, rules, lines, vias, strips)
    ensure(digest(actual) == digest(record), "差分或参考铜复核记录不符")
    if strips:
        ensure(board_plane.propose(routing, rules, lines, vias) == strips, "参考铜带与约束不符")
    return lines
