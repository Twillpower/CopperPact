"""Read schematic lock evidence from the active records resolved by page_groups."""

from .contract import string
from .sheet import ensure


# SCH_PAGE drawing primitives with a top-level lock field. A LINE is owned by
# a WIRE or BUS and has no independent lock requirement in the native format.
_PRIMITIVES = {"COMPONENT", "WIRE", "BUS", "ATTR", "TEXT", "PIN", "RECT", "ARC",
               "BEZIER", "CIRCLE", "ELLIPSE", "POLY", "MASK_REGION", "OBJ"}


def _required(kind, item):
    if kind != "ATTR":
        return kind in _PRIMITIVES
    # Even a zero coordinate is position evidence. Hidden, unplaced business
    # fields can lack flags, but an explicit lock on one still protects its owner.
    return (item["key"] in {"NET", "_NETLABEL_", "Designator", "Name", "NO_CONNECT"}
            or item.get("valueVisible") is True or item.get("keyVisible") is True
            or item.get("x") is not None or item.get("y") is not None)


def lock_report(groups):
    """Return per-record evidence and normalized lock states keyed by native root ID.

    Only payload fields are authoritative. Never scan user text, arbitrary nested
    attributes or embedded shape text. Preserve the source of the compatibility
    spelling isLocked separately from the documented locked field.
    """
    states, missing, evidence, unknown = {}, {}, {}, {}
    for owner, group in sorted(groups.items()):
        required = set()
        locked = False
        for ident, (head, item) in sorted(group.items()):
            kind = head["type"]
            flags = {k:item[k] for k in ("locked", "isLocked") if k in item}
            # Preserve explicit top-level locks even on unrecognized primitives.
            if not flags and kind not in _PRIMITIVES:
                continue
            ensure(all(type(v) is bool for v in flags.values()) and len(set(flags.values())) <= 1,
                   "原生锁定字段无效或相互矛盾 " + ident)
            record = dict(id=ident, kind=kind)
            if kind == "ATTR":
                string(item.get("key"))
                record["key"] = item["key"]
            record["required"] = ident == owner or _required(kind, item)
            if flags:
                record.update(fields=flags, locked=any(flags.values()))
                evidence.setdefault(owner, []).append(record)
                locked |= record["locked"]
            else:
                missing.setdefault(owner, []).append(record)
                if record["required"]:
                    required.add(record.get("key", kind))
        if required:
            unknown[owner] = sorted(required)
        if locked:
            states[owner] = "locked"
        elif group[owner][0]["type"] in _PRIMITIVES:
            states[owner] = "unknown" if required else "unlocked"
    return dict(locked=[key for key,state in states.items() if state == "locked"],
                unknown_locks=unknown, states=states, missing=missing, evidence=evidence)


def stable_locks(groups):
    """Bind effective states and the actual lock fields on stable primitives."""
    report = lock_report(groups)
    records = {}
    for owner,items in report["evidence"].items():
        # Child LINEs can be replaced during rerouting. Explicit locks on
        # them are still enforced via the root and retained page evidence.
        for item in items:
            if item["kind"] != "LINE" or item["locked"]:
                records.setdefault(owner,{})[item["id"]] = item["fields"]
    return dict(locked=report["locked"],unknown_locks=report["unknown_locks"],
                states=report["states"],lock_fields=records)


def check_writable(report, owners, *, strict=False):
    """Check only the requested native roots against a freshly computed report."""
    ensure(type(strict) is bool, "锁定策略必须为布尔值")
    for owner in sorted(owners):
        state = report["states"].get(owner)
        ensure(state in ("locked", "unknown", "unlocked"), "缺少原生锁定对象 " + owner)
        ensure(state != "locked", "原生对象或其从属项已锁定 " + owner)
        ensure(not strict or state == "unlocked", "目标对象缺少明确的原生锁定状态 " + owner)
