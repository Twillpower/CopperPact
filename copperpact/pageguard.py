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
        header,_,payload = line.strip().partition("||")
        payload = payload.removesuffix("|")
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
    retired = defaultdict(list)
    live = defaultdict(list)
    lines = raw.decode("utf-8-sig").rstrip().split("\n")
    for index,line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        # The final empty record can end at the field separator, without '|'.
        if index == len(lines)-1 and line.endswith("}||") and line.count("||")==1:
            line += "|"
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
            # Native replace retires an intermediate component and its attributes
            # in one ticket. Keep the IDs reserved. Live owners are still required
            # by the readback and every non-target group must match the source.
            if kind in ("COMPONENT", "ATTR") and not payload and line.endswith("|||"):
                ensure(set(head) == {"type","ticket","id"} and type(head["ticket"]) is int
                       and head["ticket"] > 0, "换料删除记录无效")
                retired[head["ticket"]].append((kind,ident))
                continue
            ticket = head.pop("ticket", None)
            ensure("_retired_attributes" not in head, "原生记录包含保留字段")
            data = decode(payload)
            if type(ticket) is int:
                live[ticket].append((head,data))
            yield ident, (head,data)
    ensure(found, "缺原生图页")
    for ticket,removed in retired.items():
        kinds = [k for k,_ in removed]
        if "COMPONENT" in kinds:
            ensure(kinds.count("COMPONENT")==1 and "ATTR" in kinds, "换料删除记录不成组")
            continue
        # A retained component can lose optional attributes when the library
        # changes its field names. Bind every retired ID to its sole live owner
        # in the group digest, so any such change outside the target still fails.
        group = live[ticket]
        owners = [h for h,_ in group if h["type"]=="COMPONENT"]
        attrs = [v for h,v in group if h["type"]=="ATTR"]
        ensure(len(owners)==1 and len(group)==len(attrs)+1 and
               all(v.get("parentId")==owners[0]["id"] for v in attrs) and
               all(sum(v.get("key")==k for v in attrs)==1 for k in ("Designator","Name")),
               "换料删除记录不成组")
        owners[0]["_retired_attributes"] = sorted(i for _,i in removed)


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
