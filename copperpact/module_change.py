"""Apply a whole set of optional branches to an isolated, verified copy."""
import re

from .contract import decode, digest
from .drawing import invoke, reopen, store
from .module_sheet import routes
from .native_locks import check_writable
from .placement import attributes, pins_at
from .pageguard import page_groups
from .revision import snapshot
from .sheet import design_check, ensure
from .terminals import edges, guard_from_page
from .workspace import clone, files_of, fingerprint


def delta(old,new):
    a,b = old["parts"],new["parts"]
    plus,minus = b.keys()-a.keys(),a.keys()-b.keys()
    changed = plus|minus
    ensure(bool(plus)!=bool(minus) and changed<={"enable","uv","filter","led","limit"}
           and ("uv" in changed)==("filter" in changed) and ("led" in changed)==("limit" in changed),
           "需增删完整模块，不能替换核心电路")
    for k in a.keys() & b.keys():
        code = a[k]["code"]
        ensure(a[k]==b[k] and old["oracle"][a[k]["ref"]]==new["oracle"][b[k]["ref"]] and
               old["page"]["shapes"][code]==new["page"]["shapes"][code],"保留器件、引脚或坐标发生变化")
    def fixed(j):
        return {**{k:j[k] for k in ("name","project_id","schema")},
                "page":{k:v for k,v in j["page"].items() if k!="shapes"}}
    ensure(old["page"].get("modular") and fixed(old)==fixed(new),"图框或工程不一致")
    return plus,minus


def plan(job,keys=None):
    shapes = job["page"]["shapes"]
    return routes(job,{p["ref"]:list(pins_at(p,shapes[p["code"]])) for p in job["parts"].values()},keys)


def wire_ids(job,obs,keys=None):
    def key(w):
        return (w["net"],tuple(edges(w["line"])))
    found = {key(w):w["id"] for w in obs["wires"]}
    expected = {key(w) for w in plan(job)}
    ensure(set(found)==expected and len(found)==len(obs["wires"])==len(plan(job)),
           "重开导线或网标与预览不符")
    return sorted(found[key(w)] for w in plan(job,keys))


def split_deleted(raw,page_id):
    """Separate 4.1 deletion headers for a module copy only. Reserve every ID."""
    active = False
    seen,removed,lines = set(),{},[]
    source = raw.decode("utf-8-sig").rstrip().split("\n")
    for index,line in enumerate(source):
        text = line.strip()
        if text:
            header,sep,payload = text.partition("||")
            ensure(sep,"原生记录结构不完整")
            h = decode(header)
            if h["type"]=="DOCHEAD":
                doc = decode(payload.removesuffix("|"))
                active = doc.get("docType")=="SCH_PAGE" and doc.get("uuid")==page_id
            elif active:
                ident = h["id"]
                ensure(ident not in seen,"原生图元身份重复")
                seen.add(ident)
                if payload=="|" or (not payload and index==len(source)-1):
                    ensure(set(h)=={"id","ticket","type"} and type(h["ticket"]) is int and
                           h["ticket"]>0 and re.fullmatch("[a-f0-9]{16}",ident) and
                           h["type"] in ("COMPONENT","ATTR","WIRE","LINE"),"非法删除记录")
                    removed[ident] = h["type"]
                    continue
                ensure(payload,"空记录不在文件末尾")
        lines.append(line)
    return "\n".join(lines).encode("utf8"),removed


def native(folder,obs):
    raw, = [v for k,v in files_of(folder).items() if k.endswith(".esch2")]
    live,removed = split_deleted(raw,obs["page"])
    return page_groups(live,obs["page"]),guard_from_page(live,obs),removed


def check_labels(job,obs,guard):
    labels = guard["display_names"]
    ids = {p["ref"]:p["primitive"] for p in obs["parts"]}
    for k,p in job["parts"].items():
        name = labels.get(ids[p["ref"]])
        if k=="pull":
            valid = name=="10kΩ"
        elif k=="limit":
            match = re.fullmatch(r"0603WAF(\d{3})0T5E",p["binding"]["name"])
            valid = match and name==match[1]+"Ω"
        elif k in ("ain","aout","bin","bout"):
            valid = name=="2.2uF"
        elif k=="filter":
            valid = name=="100nF"
        else:
            valid = name==p["binding"]["name"]
        ensure(valid,"原生显示值与选型不符 "+p["ref"])


def check_deleted(expected,actual):
    # EDA also retires temporary attribute IDs absent from the source.
    # All old children must retire with their exact type. Newly retired
    # owners or lines are never allowed. All remaining groups match in full.
    ensure(expected.items()<=actual.items() and
           all(actual[k]=="ATTR" for k in actual.keys()-expected.keys()) and
           (len(actual)==len(expected) or "COMPONENT" in expected.values()),
           "删除记录缺失或超出模块范围")


def readback(folder,job,obs,retained,added,expected):
    new = set(wire_ids(job,obs,added))
    refs = {job["parts"][k]["ref"] for k in added}
    new.update(p["primitive"] for p in obs["parts"] if p["ref"] in refs)
    groups,guard,removed = native(folder,obs)
    check_labels(job,obs,guard)
    check_deleted(expected,removed)
    ensure(not added or removed==expected,"新增模块时出现意外删除记录")
    ensure(not new.intersection(retained) and new<=groups.keys() and
           {k:digest(v) for k,v in groups.items() if k not in new}==retained,
           "模块以外的图元或属性发生变化")
    return dict(retained_groups=len(retained),retained_sha256=digest(retained),
                retired_records=len(removed),retired_sha256=digest(removed))


def apply(saved,job,approval=None, *, foreground=False):
    root = saved["folder"]
    old,obs,receipt,sha = snapshot(root)
    ensure(sha==saved["sha256"] and digest(old)==saved["job_sha256"] and not design_check(job),
           "原图或目标已变化")
    added,removed = delta(old,job)
    refs = sorted((job if added else old)["parts"][k]["ref"] for k in added|removed)
    wires = wire_ids(old,obs,removed)
    targets = set(wires)|{receipt["ids"][r] for r in refs if removed}
    groups,guard,expected = native(root,obs)
    check_labels(old,obs,guard)
    if expected:
        from .records import read_request
        from .workspace import run_folder
        report = read_request(run_folder(root)/"report.json")[0]
        ensure(report.get("retired_sha256")==digest(expected),"原图删除记录与核验版不一致")
    check_writable(guard,targets)
    ensure(targets<=groups.keys(),"缺少待移除图元")
    retained = {k:digest(v) for k,v in groups.items() if k not in targets}
    expected.update({i:h["type"] for k in targets for i,(h,_) in groups[k].items()})
    change = dict(kind="modules",base=sha,input_sha256=digest(old),target_sha256=digest(job),
                  observed=digest(obs),native=digest(guard),retained_sha256=digest(retained),
                  added=sorted(added),removed=sorted(removed),refs=refs,wires=wires)
    token = digest(change)
    if approval is None:
        return change,token
    ensure(approval==token,"模块改图确认已过期")
    project = clone(root,sha)
    version = project.check_host()
    ensure(fingerprint(root)==sha,"原图已变化")
    store(project.folder,"drawing.json",job)
    store(project.folder,"proposal.json",change)
    store(project.folder,"routes.json",plan(job))
    ids = dict(receipt["ids"])
    if foreground:
        from .visual import perform, steps
        if added:
            shapes = job["page"]["shapes"]
            parts = [dict(p,anchors=attributes(p,shapes[p["code"]])) for k,p in job["parts"].items() if k in added]
            ensure(sorted(p["ref"] for p in parts)==refs and not ids.keys()&set(refs),"新增器件与预览不符")
            actions = steps(job,parts,plan(job,added),initial=False)
        else:
            actions = [("移除模块及连线","prune",dict(remove=refs,wires=wires))]
        project,result = perform(project,job,actions,receipt)
        final = result["ids"]
        ensure(result["page"]==receipt["page"] and set(final)=={p["ref"] for p in job["parts"].values()}
               and all(final[r]==ids[r] for r in ids.keys() & final.keys()),"图页或保留器件身份变化")
    else:
        result = _batch(project,job,added,refs,wires,receipt,ids)
    store(project.folder,"receipt.json",result)
    return reopen(project,job,result,version,module_guard=(retained,added,expected),sources=[(root,sha)])


def _batch(project,job,added,refs,wires,receipt,ids):
    with project.opened():
        if added:
            shapes = job["page"]["shapes"]
            parts = [dict(p,anchors=attributes(p,shapes[p["code"]])) for k,p in job["parts"].items() if k in added]
            placement = invoke(project,"place",parts=parts,title=None)
            lines = routes(job,placement["pins"],added)
            ensure(lines==plan(job,added) and sorted(placement["ids"])==refs and not ids.keys()&set(refs),
                   "新增器件与预览不符")
            ids.update(placement["ids"])
            result = invoke(project,"connect",ids=ids,routes=lines,frames=[],append=True)
        else:
            result = invoke(project,"prune",ids=ids,remove=refs,wires=wires)
            for r in refs:
                del ids[r]
        ensure(result==dict(ids=ids,page=receipt["page"]),"图页或保留器件身份变化")
    return result
