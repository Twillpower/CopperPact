"""Replay ordered fault and restart evidence against a latched shutdown budget."""
from fractions import Fraction

from .contract import fields
from .electrical import _num
from .sheet import ensure


_RECOVERY = {"restore": "loss", "healthy": "unhealthy"}
_FAULTS = set(_RECOVERY.values())
_EVENTS = _FAULTS | _RECOVERY.keys() | {"inhibit", "off", "proof", "release", "request", "run"}


def _validate(events):
    ensure(type(events) is list and events, "复电检查需要事件记录")
    previous = -1
    for row in events:
        ensure(type(row) is list and len(row) == 2, "复电事件需要时刻和名称")
        at, name = row
        ensure(_num(at) > previous, "复电事件时刻必须严格递增")
        ensure(type(name) is str and name in _EVENTS, "未知复电事件")
        previous = at


def evaluate(spec, off_us, warning_us):
    """Start in operation. Every trip must end in a fresh, qualified restart."""
    fields(spec, ("stable_us", "proof_us", "proof_max_age_us", "events"))
    stable = _num(spec["stable_us"], 1)
    testing = _num(spec["proof_us"], 1)
    age_limit = _num(spec["proof_max_age_us"], 1)
    ensure(all(type(v) in (int, Fraction) for v in (off_us, warning_us))
           and 0 < warning_us < off_us, "报警与关断预算不符")
    events = spec["events"]
    _validate(events)
    computed = dict(restart_faults=0, restart_cycles=0)
    margins = {}

    def reject(at, reason):
        computed["restart_error_us"] = at
        margins["restart_" + reason] = -1
        return computed, margins

    def measure(name, elapsed, bound, *, minimum=False):
        key = "restart_" + name + "_us"
        worst = min if minimum else max
        value = worst(computed.get(key, elapsed), elapsed)
        computed[key] = value
        margins[key] = value - bound if minimum else bound - value

    faults = set()
    trip = restored = inhibited = off = proof = None
    released = requested = False
    for at, event in events:
        if event in _FAULTS:
            if event in faults:
                return reject(at, "edges")
            faults.add(event)
            computed["restart_faults"] += 1
            # Do not let a bouncing input extend either shutdown deadline.
            if trip is None:
                trip = at
                inhibited = off = None
            restored = proof = None
            released = requested = False
        elif trip is None:
            return reject(at, "missing_fault")
        elif event in _RECOVERY:
            cause = _RECOVERY[event]
            if cause not in faults:
                return reject(at, "edges")
            faults.remove(cause)
            if not faults:
                restored = at
        elif event == "inhibit":
            if inhibited is not None:
                return reject(at, "inhibit")
            inhibited = at
            measure("warning", at - trip, warning_us)
        elif event == "off":
            if inhibited is None or off is not None:
                return reject(at, "shutdown")
            off = at
            measure("off", at - trip, off_us)
        elif event == "proof":
            if off is None or restored is None:
                return reject(at, "unready")
            # Reserve the entire measurement, not only its completion edge.
            start = at - testing
            measure("wait", start - trip, off_us, minimum=True)
            measure("stable", start - restored, stable, minimum=True)
            measure("idle", start - (off if proof is None else proof), 0, minimum=True)
            proof = at
            released = requested = False
        elif proof is None:
            return reject(at, "missing_proof")
        elif event == "release":
            released, requested = True, False
        elif event == "request":
            if not released:
                return reject(at, "missing_release")
            measure("max_age", at - proof, age_limit)
            released, requested = False, True
        else:  # run
            if not requested:
                return reject(at, "missing_request")
            computed["age_us"] = at - proof
            measure("max_age", at - proof, age_limit)
            computed["restart_cycles"] += 1
            trip = None

    if trip is not None:
        return reject(events[-1][0], "incomplete")
    return computed, margins
