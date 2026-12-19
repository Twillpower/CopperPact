"""Read-only three-way guard for annotations on closed, verified folios."""

from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import re

from .contract import decode, digest, fields, string
from .folio import verify
from .folio_wires import inspect_wires, saved_groups, text_conflicts
from .lettering import advance
from .native_locks import lock_report
from .pageguard import device_attributes
from .sheet import ensure
from .workspace import files_of, fingerprint, run_folder


def _evidence(root):
    def read(name):
        path = root / (name + ".json")
        ensure(path.is_file() and path.resolve(strict=True) == path and path.stat().st_nlink == 1,
               "缺失或重定向的工程记录 " + name)
        with path.open("rb") as stream:
            data = stream.read(32_000_001)
        ensure(len(data) <= 32_000_000, "工程记录过大")
        return decode(data.decode("utf-8-sig"))

    job, obs, receipt, report = map(read, ("job", "observed", "receipt", "report"))
    checked = verify(job, obs)
    checked["checks"]["native"] = []
    ensure(checked["consistent"] and obs.get("native") == [] and
           report.get("mode") == "eda" and report.get("status") == "review_required" and
           report.get("consistent") is True and report.get("release_allowed") is False and
           all(report.get(k) == v for k, v in checked.items()), "基线缺少一致的原生核验")
    ensure(report["receipt_sha256"] == digest(receipt) and
           receipt["ids"] == [p["id"] for p in obs["pages"]] and
           receipt["units"] == [{u: v["id"] for u, v in p["units"].items()} for p in obs["pages"]],
           "原生回执与图页身份不符")
    physical = receipt["physical"]
    fields(physical, job["parts"])
    ensure(len(set(physical.values())) == len(physical), "物理标识重复")
    for uid in physical.values():
        string(uid)
    return job, receipt, report


def _stable(record):
    # Drop save counters only in native document and project index headers.
    return {k: v for k, v in record.items() if k not in ("updateTime", "version")}


def _documents(raw):
    """Keep embedded libraries, lock fields, and all non-page document records."""
    current = None
    docs, pages = {}, []
    for line in raw.decode("utf-8-sig").split("\n"):
        if not line.strip():
            continue
        header, sep, body = line.strip().removesuffix("|").partition("||")
        ensure(sep, "工程文档结构不完整")
        record = decode(header)
        record.pop("ticket", None)
        if record["type"] == "DOCHEAD":
            item = _stable(decode(body))
            kind, uid = item["docType"], item["uuid"]
            # A new editing session changes only the saved page's client ID.
            # Presence, page UUID, editor version and library clients remain bound.
            if kind == "SCH_PAGE" and "client" in item:
                ensure(type(item["client"]) is str and re.fullmatch(r"[0-9a-f]{16}", item["client"]),
                       "图页客户端标识格式不明")
                item["client"] = True
            current = digest([kind, uid])
            ensure(current not in docs, "原生文档身份重复")
            docs[current] = [digest([record, item])]
            if kind == "SCH_PAGE":
                pages.append(uid)
                current = None  # Compared separately by primitive and child ID.
        elif current is not None:
            docs[current].append(digest([record, decode(body) if body else None]))
        else:
            ensure(pages, "缺少原生文档头")
    ensure(docs, "缺少原生文档")
    return pages, digest({k: sorted(v) for k, v in docs.items()})


def _snapshot(root, job, receipt, *, defaults=None):
    ids = receipt["ids"]
    files = files_of(root, pages=len(ids))
    stamp = digest({name: sha256(raw).hexdigest() for name, raw in files.items()})
    index = decode(files.pop("Circuit.eprj3").decode("utf-8-sig"))
    profile = index["profile"]
    sheets = profile["sheets"]
    ensure(index["name"] == job["project_id"] and index["format"] == "folder" and
           set(sheets) == set(ids) and set(profile["schematics"]) == {receipt["schematic"]},
           "工程或图页身份不符")
    for table in profile.values():
        for uid, row in table.items():
            table[uid] = _stable(row)
    fixed = {"Circuit.eprj3": digest(index)}
    groups = {}
    for name, raw in files.items():
        pages, fixed[name] = _documents(raw)
        if name.endswith(".esch2"):
            ensure(len(pages) == 1 and pages[0] in ids, "图页缺失或身份不明")
            uid = pages[0]
            number = ids.index(uid) + 1
            title = job["pages"][number-1]["name"]
            row = sheets[uid]
            ensure(number not in groups and row["uuid"] == uid and row["title"] == title and
                   row["schematic_uuid"] == receipt["schematic"] and row["zIndex"] == number,
                   "图页身份、顺序或名称变化 " + title)
            groups[number] = saved_groups(raw, uid)
            if defaults is not None:
                defaults[number] = device_attributes(raw)
            meta = groups[number]["META"]["META"][1]
            ensure(meta["schematic"] == receipt["schematic"] and meta["title"] == title and
                   meta["zIndex"] == number, "图页元数据不符 " + title)
        else:
            ensure(not pages and not name.endswith(".eprj3"), "意外的工程或图页")
    ensure(len(groups) == len(ids), "缺少原生图页")
    return stamp, fixed, groups


def _attrs(group):
    return {v["key"]: v.get("value") for h, v in group.values() if h["type"] == "ATTR"}


_IDENTITY = ("Designator", "Unique ID", "Symbol", "Device", "Footprint")
_PART = {"Manufacturer", "Manufacturer Part", "Supplier", "Supplier Part", "Supplier Footprint",
         "Part Number", "Add into BOM", "Convert to PCB"}
_RATINGS = {"Value", "Tolerance", "Temperature Coefficient", "Power(Watts)", "Voltage Rating",
            "Voltage Rated", "Voltage Rating (Max)", "Current Rating", "DC Resistance(DCR)",
            "Equivalent Series Resistance(ESR)", "Capacitance", "Inductance", "Resistance"}
# Report a changed source attribute before a dependent display name.
_PROPERTIES = (*sorted(_PART | _RATINGS), "Name")
_SCALE = {"p": -12, "n": -9, "u": -6, "µ": -6, "μ": -6, "m": -3, "": 0,
          "k": 3, "K": 3, "M": 6, "G": 9}


def _identity(group, owner):
    attrs = _attrs(group)
    return (group[owner][1]["partId"], *(attrs.get(k) for k in _IDENTITY))


def _quantity(value):
    """Only compare explicit units. No guessing a suffix or rounding a rating."""
    if type(value) is not str or len(value)>96:
        return None
    match = re.fullmatch(r"(±?)([0-9]+(?:\.[0-9]+)?)\s*([pnuµμmkKMG]?)(Ω|[Oo]hm|F|H|A|V|W|%)",
                         value.strip())
    if not match or (match[4]=="%" and match[3]):
        return None
    unit = "Ω" if match[4].lower()=="ohm" else match[4]
    return match[1], Fraction(match[2]) * Fraction(10)**_SCALE[match[3]], unit


def _literal(value):
    return type(value) is str and value.isprintable() and bool(value.strip()) and not value.startswith("=")


def _properties(group, owner, defaults):
    if not group:
        return {}
    component = group[owner][0]["type"]=="COMPONENT"
    attrs = {}
    for h,v in group.values():
        if h["type"]!="ATTR":
            continue
        key = v["key"]
        if key in _PROPERTIES or key in _IDENTITY:
            ensure(component and v.get("parentId")==owner, "器件属性归属不明 " + key)
        if component and v.get("parentId")==owner:
            ensure(key not in attrs, "器件属性重复 " + key)
            attrs[key] = v.get("value")
    props = dict(defaults.get(attrs.get("Device"), {}))
    for key,value in attrs.items():
        if value is not None or key not in props:
            props[key] = value
    return props


def _source(props, key):
    """Resolve one native display reference, never execute expressions."""
    value = props.get(key)
    if key=="Name" and type(value) is str:
        link = re.fullmatch(r"=\{([^{}\r\n]+)\}", value)
        if link:
            return props.get(link[1])
    return value


def _check_properties(before, after, owner, defaults):
    old, new = (_properties(group, owner, defaults) for group in (before, after))
    for key in _PROPERTIES:
        a,b = _source(old, key), _source(new, key)
        if old.get(key, ...) == new.get(key, ...) and type(a) is type(b) and a==b:
            continue
        if not _literal(a) or not _literal(b):
            raise ValueError(f"{key} 有效值无法确认")
        if a==b:
            continue
        quantity = _quantity(a)
        if key not in _PART and quantity is not None and quantity==_quantity(b):
            continue
        raise ValueError(f"{key} 有效值变化")


def _impact(job, receipt):
    """Resolve page owners using actual unit pin sets, including split packages."""
    units, ref_pages, net_pages = {}, defaultdict(set), defaultdict(set)
    for number, row in enumerate(receipt["units"], 1):
        for unit, owner in row.items():
            ref, _, suffix = unit.partition(".")
            item = job["parts"][ref]
            pins = item["units"][suffix] if suffix else item["pins"]
            nets = {item["pins"][n] for n in pins} - {None}
            units[number, owner] = (unit, ref, nets)
            ref_pages[ref].add(number)
            for net in nets:
                net_pages[net].add(number)
    return units, ref_pages, net_pages


def _delta(number, key, old, new, dependencies):
    units, ref_pages, net_pages = dependencies
    unit, ref, nets = units.get((number, key), (None, None, set()))
    related = {number} | ref_pages.get(ref, set())
    nets = set(nets)
    for group in (old, new):
        for h, v in group.values():
            if h["type"] == "ATTR" and v.get("key") in ("NET", "_NETLABEL_") and v.get("value"):
                nets.add(v["value"])
    for net in nets:
        related.update(net_pages.get(net, ()))
    return dict(page=number, id=key, type=(old or new)[key][0]["type"], unit=unit,
                nets=sorted(nets), affected_pages=sorted(related),
                records=sorted(i for i in old.keys() | new.keys() if digest(old.get(i)) != digest(new.get(i))),
                before=digest(old) if old else None, after=digest(new) if new else None)


def _kind(job, number, group, owner):
    if len(group) != 1 or group[owner][0]["type"] != "TEXT":
        return "reserved"
    item = group[owner][1]
    page = job["pages"][number-1]
    layout = job["layout"][number-1]
    text = item["value"]
    at = [item["x"], item["y"], text]
    matches = [row for row in layout["texts"] if row[:3] == at]
    if len(matches) != 1 or item.get("rotation") != 0 or item.get("align") != "LEFT_BOTTOM":
        return "reserved"
    if text in page.get("notes", []) and matches[0] in layout["texts"][2:2+len(page["notes"])]:
        return "note"
    titles = {f"{i:02d}   " + group["title"] for i, group in enumerate(page["groups"], 1)}
    if text in titles and matches[0] not in layout["texts"][:2]:
        return "group"
    return "reserved"


def _inspect(job, receipt, originals, current, strict, conflicts, defaults):
    dependencies = _impact(job, receipt)
    pages, changes, targets, wire_analysis = [], [], {}, []
    for number, uid in enumerate(receipt["ids"], 1):
        old, new = originals[number], current[number]
        offset = len(changes)
        states = lock_report(new)["states"]
        before = lock_report(old)["states"]
        texts, protected = [], []
        for unit, key in receipt["units"][number-1].items():
            ref = unit.partition(".")[0]
            ensure(old[key][key][0]["type"] == "COMPONENT" and
                   _identity(old[key], key)[1:3] == (ref, receipt["physical"][ref]), "器件与基线回执不符")
        for key in sorted(old.keys() | new.keys()):
            a, b = old.get(key, {}), new.get(key, {})
            changed = digest(a) != digest(b)
            locked = "locked" in (states.get(key), before.get(key))
            if changed:
                changes.append(_delta(number, key, a, b, dependencies))
                kind = (a or b)[key][0]["type"]
                if (kind == "META" or (a and b and a[key][0]["type"] != b[key][0]["type"])
                        or (kind == "COMPONENT" and
                            (not a or not b or _identity(a, key) != _identity(b, key)))):
                    conflicts.append(f"图页 {number} 图元身份变化 {key}")
                if before.get(key) == "locked":
                    conflicts.append(f"图页 {number} 基线锁定对象已变化 {key}")
                try:
                    _check_properties(a,b,key,defaults[number])
                except ValueError as error:
                    unit = changes[-1]["unit"] or key
                    conflicts.append(f"图页 {number} {unit} {error}")
            if changed or locked:
                protected.append(key)
            if not b or b[key][0]["type"] != "TEXT":
                continue
            item = b[key][1]
            role = _kind(job, number, a, key) if a else "reserved"
            state = states.get(key, "unknown")
            editable = (not changed and not locked and role != "reserved" and
                        (state == "unlocked" or not strict))
            text = dict(id=key, text=item["value"], x=item["x"], y=item["y"],
                        kind=role, locked=locked, lock_state=state, editable=editable)
            texts.append(text)
            targets[number,key] = text
        locked = {owner for owner,state in before.items() if state=="locked"}
        analysis = inspect_wires(job,receipt,number,old,new,locked,changes[offset:],dependencies[2])
        if analysis is not None:
            wire_analysis.append(analysis)
            if "error" in analysis:
                conflicts.append(analysis["error"])
        if not analysis or "error" not in analysis:
            text_conflicts(new, protected, texts)
        pages.append(dict(number=number, id=uid, name=job["pages"][number-1]["name"],
                          texts=texts, protected=protected, locks=states))
    return pages, changes, targets, wire_analysis


def _propose(changes, targets, conflicts):
    ensure(type(changes) is list and 1 <= len(changes) <= 256, "需要非空的改字清单")
    approved = {}
    for row in changes:
        fields(row, ("page", "id", "before", "after"))
        number, key, before, after = (row[k] for k in ("page", "id", "before", "after"))
        ensure(type(number) is int and number > 0, "图页编号无效")
        for value in (key, before, after):
            string(value)
        ensure((number,key) not in approved and before != after and after.isprintable(), "重复或无效的改字提案")
        target = targets.get((number,key))
        if target and target.get("wire_conflicts"):
            conflicts.append(f"图页 {number} 说明与手改或锁定导线相交 {key}")
        elif not target or not target["editable"] or before != target["text"]:
            conflicts.append(f"图页 {number} 目标受保护、不存在或原文已变化 {key}")
        elif (advance(after) > advance(before) or
              (target["kind"] == "group" and (not after.startswith(before[:5]) or not after[5:].strip()))):
            conflicts.append(f"图页 {number} 文字变宽或标题编号变化 {key}")
        approved[number,key] = after
    return approved


def _verify_saved(current, saved, approved, conflicts):
    for number, groups in current.items():
        for key in sorted(groups.keys() | saved[number].keys()):
            expected = groups.get(key)
            if (number,key) in approved:
                expected = deepcopy(expected)
                expected[key][1]["value"] = approved[number,key]
            if digest(expected) != digest(saved[number].get(key)):
                conflicts.append(f"图页 {number} 保存后图元不符 {key}")


def _review(base, current, changes, approval, result, strict):
    ensure(type(strict) is bool, "严格锁定选项无效")
    base, current = run_folder(base), run_folder(current)
    job, receipt, report = _evidence(base)
    # The immutable embedded library digest binds these defaults for both copies.
    defaults = {}
    original_sha, fixed, originals = _snapshot(base, job, receipt, defaults=defaults)
    ensure(original_sha == report["project_sha256"], "基线工程已改变")
    current_sha, metadata, snapshot = _snapshot(current, job, receipt)
    stamp = digest(dict(schema="copperpact.folio.guard.v3", report=digest(report),
                        current=current_sha, changes=changes, strict=strict))
    if approval is not None:
        ensure(changes is not None and approval == stamp, "批准摘要与当前工程或提案不符")
    conflicts = []
    if fixed != metadata:
        conflicts.append("人工副本的工程配置、文档或原生库变化")
    pages, protected, targets, wire_analysis = _inspect(job,receipt,originals,snapshot,strict,conflicts,defaults)
    approved = _propose(changes, targets, conflicts) if changes is not None else {}
    phase = "inventory" if changes is None else ("preview" if approval is None else "approved")
    saved_sha = None
    count = len(pages)
    if result is not None:
        result = run_folder(result)
        ensure(approval is not None and result not in (base,current), "核对结果需要已批准的独立副本")
        saved_sha, other, saved = _snapshot(result, job, receipt)
        if metadata != other:
            conflicts.append("保存后工程配置、文档或原生库发生变化")
        if not conflicts:
            _verify_saved(snapshot, saved, approved, conflicts)
        ensure(saved_sha == fingerprint(result, pages=count), "核对过程中结果发生变化")
        phase = "verified"
    ensure(original_sha == fingerprint(base, pages=count) and current_sha == fingerprint(current, pages=count),
           "核对过程中工程发生变化")
    return dict(mode="offline", phase=phase, project_id=job["project_id"], input_sha256=stamp,
                base_sha256=original_sha, current_sha256=current_sha, result_sha256=saved_sha,
                pages=pages, changes=changes or [], protected=protected, conflicts=conflicts,
                wire_analysis=wire_analysis,
                status="rejected" if conflicts else "review_required", consistent=not conflicts,
                can_apply=not conflicts and phase=="approved", release_allowed=False)


def review(base, current, changes=None, *, approval=None, result=None, strict=False):
    """Compare verified base, closed user copy and optionally a closed result. Never write."""
    try:
        return _review(base, current, changes, approval, result, strict)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("多页工程记录不完整或身份不明") from exc
