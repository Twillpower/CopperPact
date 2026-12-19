"""Compare the saved schematic page by native object, including its children."""
from collections import defaultdict

from .contract import decode, digest, string
from .sheet import ensure
from .workspace import files_of


def device_attributes(raw):
    """Index local DEVICE defaults by UUID, without loading libraries or executing values."""
    defaults = {}
    current = None
    for line in raw.decode("utf-8-sig").split("\n"):
        if not line.strip():
            continue
        header,_,payload = line.strip().removesuffix("|").partition("||")
        kind = decode(header)["type"]
        if kind=="DOCHEAD":
            doc = decode(payload)
            current = doc.get("uuid") if doc.get("docType")=="DEVICE" else None
        elif current and kind=="META":
            attrs = decode(payload).get("attributes")
            # Ambiguous or incomplete library metadata cannot justify tighter clearance.
            defaults[current] = attrs if type(attrs) is dict and current not in defaults else {}
    return defaults


def page_state(folder, page):
    files = files_of(folder)
    raw = next(data for name, data in files.items() if name.endswith(".esch2"))
    return raw_state(raw, page)


def _records(raw, page):
    active = found = False
    seen = set()
    for line in raw.decode("utf-8-sig").split("\n"):
        line = line.strip()
        if not line:
            continue
        header, sep, payload = line.removesuffix("|").partition("||")
        ensure(sep, "原生记录结构不完整")
        head = decode(header)
        kind = head.get("type")
        string(kind)
        if kind == "DOCHEAD":
            doc = decode(payload)
            active = doc.get("docType") == "SCH_PAGE" and doc.get("uuid") == page
            ensure(not (active and found), "图页身份重复")
            found |= active
        elif active:
            ident = head.get("id")
            string(ident)
            ensure(ident not in seen, "原生图元身份重复")
            seen.add(ident)
            # A changed wire can leave a tombstone for a retired child segment.
            if kind == "LINE" and not payload and line.endswith("|||"):
                continue
            head.pop("ticket", None)
            yield ident, (head, decode(payload))
    ensure(found, "缺原生图页")


def _parent(records, ident):
    head, data = records[ident]
    parent = data.get("parentId")
    if head["type"] == "LINE" and data.get("lineGroup"):
        ensure(not parent or parent == data["lineGroup"], "线段归属不唯一")
        parent = data["lineGroup"]
    if parent is None or parent == "":
        return None
    string(parent)
    if parent not in records and head["type"] == "ATTR" and data.get("key") == "NO_CONNECT":
        # A pin has no separate page record. Its address is <component ID>-<pin ID>.
        owner, _, pin = parent.rpartition("-")
        ensure(pin and owner in records and records[owner][0]["type"] == "COMPONENT",
               "无法确定不连接标记所属器件")
        return owner
    ensure(parent in records, "缺少从属图元的父对象")
    return parent


def page_groups(raw, page):
    """Resolve locks and preservation to the same root, even on grandchildren."""
    string(page)
    records = dict(_records(raw, page))
    owners, groups = {}, defaultdict(dict)
    for ident, record in records.items():
        path = set()
        key = ident
        while key not in owners:
            ensure(key not in path, "图元从属关系成环")
            path.add(key)
            parent = _parent(records, key)
            if parent is None:
                break
            key = parent
        owner = owners.get(key, key)
        owners.update(dict.fromkeys(path, owner))
        groups[owner][ident] = record
    return groups


def raw_state(raw: bytes, page: str) -> dict[str, str]:
    """Ignore save tickets and record order. Keep IDs, types, style and full payloads."""
    return {key: digest(group) for key,group in page_groups(raw,page).items()}
