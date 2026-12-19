"""Apply approved independent text edits to a fresh copy. Never open the originals."""
import json

from .contract import decode, digest, fields, string
from .drawing import store
from .folio_guard import _evidence, review
from .folio_host import _invoke
from .library import EdaError, Project, require
from .sheet import ensure
from .workspace import files_of, fingerprint, run_folder


# The editor receives no executable text from a proposal. Each phase must find
# the same schematic, page and exact text at the original native coordinates.
_TEXT = """
const a=__CLI__.args, editor=eda.dmt_EditorControl, text=eda.sch_PrimitiveText;
const boards=await eda.dmt_Board.getAllBoardsInfo();
const s=boards[0]?.schematic, p=s?.page[a.index];
if(boards.length!==1||s?.uuid!==a.schematic||p?.uuid!==a.page||p?.name!==a.name)
  return {failure:"page identity"};
const tab=await editor.openDocument(p.uuid);
if(!tab||!await editor.waitForDocumentReady(tab)||!await editor.activateDocument(tab))
  return {failure:"activate"};
async function sync(){
  return (await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}))?.ok===true;
}
async function matches(t, expected) {
  const item=await text.get(t.id);
  return item && item.getState_PrimitiveId()===t.id && item.getState_Content()===expected
    && item.getState_X()===t.x && item.getState_Y()===t.y
    && (!item.getState_Locked || item.getState_Locked()===false);
}
if(!await sync())return {failure:"consistency"};
for(const t of a.changes)
  if(!await matches(t,a.phase==="read"?t.after:t.before))return {failure:"text "+t.id};
if(a.phase==="write"){
  for(const t of a.changes){
    if(!await matches(t,t.before))return {failure:"stale "+t.id};
    await text.modify(t.id,{content:t.after});
    if(!await matches(t,t.after))return {failure:"modify "+t.id};
  }
  if(!await eda.sch_Document.save()||!await sync())return {failure:"save"};
}
return {ids:a.changes.map(t=>t.id)};
"""


def _texts(project, plan, receipt, phase):
    for page in plan["pages"]:
        lookup = {item["id"]: item for item in page["texts"]}
        rows = [dict(row, x=lookup[row["id"]]["x"], y=lookup[row["id"]]["y"])
                for row in plan["changes"] if row["page"] == page["number"]]
        if not rows:
            continue
        args = dict(phase=phase, index=page["number"]-1, schematic=receipt["schematic"],
                    name=page["name"], page=page["id"], changes=rows)
        data = json.dumps(args, separators=(",",":"))
        require(len(data)+data.count('"')+len(_TEXT)<28000, "文本批次超出 CLI 容量")
        project.guard()
        result = project.call("invoke","--session",project.sid,"--timeout","120000",
                              "--code",_TEXT,"--args",data)
        require(result == dict(ids=[r["id"] for r in rows]), "文字核对失败 " + page["name"] +
                " " + str(result.get("failure","") if type(result) is dict else "")[:120])


def _physical(data):
    """Index native rows by physical reference and pin, independent of export order."""
    fields(data, ("rows", "drc"))
    ensure(type(data["rows"]) is list and type(data["drc"]) is list, "缺少原生网表或 DRC")
    parts = {}
    for row in data["rows"]:
        fields(row, ("ref","uid","code","pins","footprint"))
        ref = row["ref"]
        for field in ("ref","code","uid","footprint"):
            string(row[field])
        ensure(ref not in parts, "整板重复位号 " + ref)
        pins = {}
        for number, net, name in row["pins"]:
            string(number)
            ensure(number not in pins, "整板重复脚号 " + ref)
            pins[number] = (net, name or "")
        parts[ref] = dict(uid=row["uid"], code=row["code"], footprint=row["footprint"], pins=pins)
    return parts


def _reference(base, job, receipt):
    path = base / "netlist.json"
    ensure(path.is_file() and path.resolve(strict=True)==path and path.stat().st_nlink==1 and
           path.stat().st_size <= 32_000_000, "缺少基线原生网表")
    data = decode(path.read_text(encoding="utf-8-sig"))
    parts = _physical(data)
    ensure(not data["drc"] and set(parts)==set(job["parts"]), "基线物理器件或 DRC 不符")
    for ref, part in job["parts"].items():
        row = parts[ref]
        names = dict(job["library"][part["code"]]["pins"])
        ensure(row["code"] == part["code"] and row["uid"]==receipt["physical"][ref] and
               row["pins"] == {n:(net,names[n] or "") for n,net in part["pins"].items()},
               "基线整板网表不符 " + ref)
    return parts


def _netlist(project, receipt, original, name):
    data = _invoke(project, "netlist", ids=receipt["ids"])
    store(project.folder, name, data)
    actual = _physical(data)
    return dict(drc=data["drc"], netlist=sorted(ref for ref in original.keys() | actual.keys()
                                               if original.get(ref) != actual.get(ref)))


def _execute(project, base, current, plan, receipt, original, strict):
    count = len(plan["pages"])
    version = project.check_host()
    for name, raw in files_of(current, pages=count).items():
        target = project.path.parent / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(raw)
    require(fingerprint(project.folder, pages=count)==plan["current_sha256"], "副本摘要不符")
    store(project.folder, "proposal.json", plan)
    with project.opened():
        _texts(project, plan, receipt, "check")
        before = _netlist(project, receipt, original, "before.json")
        require(fingerprint(base, pages=count)==plan["base_sha256"] and
                fingerprint(current, pages=count)==plan["current_sha256"], "批准后原件发生变化")
        if not any(before.values()):
            _texts(project, plan, receipt, "write")
    if any(before.values()):
        result = dict(plan, phase="blocked", conflicts=["人工保存版的物理网表或 DRC 与基线不符"])
        checks = before
    else:
        with project.opened():
            _texts(project, plan, receipt, "read")
            checks = _netlist(project, receipt, original, "netlist.json")
        result = review(base, current, plan["changes"], approval=plan["input_sha256"],
                        strict=strict, result=project.folder)
    checks["native"] = result["conflicts"]
    clean = not any(checks.values())
    result.update(mode="eda", bridge=version, folder=project.folder.as_posix(), checks=checks,
                  can_apply=False, consistent=clean, status="review_required" if clean else "rejected")
    store(project.folder,"report.json", result)
    return result


def execute(base, current, changes=None, approval=None, strict=False):
    """Read-only by default. A matching digest only authorizes a new independent copy."""
    plan = review(base, current, changes, approval=approval, strict=strict)
    if not plan["can_apply"]:
        return plan
    base, current = run_folder(base), run_folder(current)
    job, receipt, report = _evidence(base)
    ensure(report["project_sha256"] == plan["base_sha256"], "基线摘要已变化")
    original = _reference(base, job, receipt)
    project = Project(drawing=True)
    try:
        return _execute(project, base, current, plan, receipt, original, strict)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as err:
        raise EdaError(f"多页文字改版未完成 · {project.folder.name} · 保留副本，请重新预览 · {err}") from err
