"""Project-bound snapshots for interrupted, initial single-sheet drawings.

A snapshot contains data, never Python/JS, pairing credentials or an earlier approval.
Only the current project's selected plan may be resumed, always on a new native copy.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import re
from secrets import token_hex

from .contract import decode, digest, fields
from .project_store import check_path, _replace
from .sheet import design_check, ensure
from .workspace import files_of, run_folder

_SCHEMA = "copperpact.checkpoint.v1"
_PCB_SCHEMA = "copperpact.pcb-checkpoint.v1"
_HEADER_LIMIT = 8_000_000
_ID = re.compile("[a-f0-9]{32}")


def plan(job):
    from .placement import attributes
    from .routing import preview_routes
    from .visual import steps
    ensure(job["schema"] == "copperpact.drawing.v2" and not design_check(job), "图纸与独立预期不符")
    shapes = job["page"]["shapes"]
    parts = [dict(p, anchors=attributes(p,shapes[p["code"]])) for p in job["parts"].values()]
    routes = preview_routes(job)
    return steps(job, parts, routes, initial=True), routes


def _hashes(data):
    return {name:sha256(raw).hexdigest() for name,raw in data.items()}


def _filename(name):
    # Paths are untrusted even when every stored checksum matches.
    ensure(isinstance(name,str) and re.fullmatch(r"[^\\:\x00-\x1f]+", name) and
           all(part and not part.endswith((".", " ")) and
               not re.fullmatch(r"(?i)(?:con|prn|nul|aux|com[1-9]|lpt[1-9])(?:\..*)?",part)
               for part in name.split("/")) and
           Path(name).suffix.lower() in {".eprj3",".esch2",".ecfg",".epcb2",".epan2"},
           "保存点含不支持的文件名")


def _validate_receipt(job, index, receipt):
    fields(receipt, ("page","ids"))
    refs = [p["ref"] for p in job["parts"].values()]
    ids = receipt["ids"]
    ensure(type(receipt["page"]) is str and receipt["page"] and type(ids) is dict and
           len(refs)==len(set(refs)) and set(ids)==set(refs[:max(0,index-1)]) and
           all(isinstance(v,str) and v for v in ids.values()) and len(set(ids.values()))==len(ids),
           "图页、已放置器件和保存步数不符")


def _summary(meta):
    return {k:meta[k] for k in ("name","index","total","completed","next","legacy","sha256")}


def _description(actions,index):
    ensure(type(index) is int and 0 <= index <= len(actions), "保存点进度越界")
    return dict(index=index,total=len(actions),completed=actions[index-1][0] if index else "",
                next=actions[index][0] if index<len(actions) else "保存重开核验")


def _path(project, key, *, pcb=False):
    ensure(isinstance(key,str) and _ID.fullmatch(key), "断点编号无效")
    check_path(project,folder=True)
    root = project/"checkpoints"
    check_path(root,folder=True)
    return root / (key+(".cpb" if pcb else ".cps"))


def _read(project, key, *, summary=False, pcb=False):
    path = _path(project,key,pcb=pcb)
    check_path(path,limit=_HEADER_LIMIT+32_000_004)
    with path.open("rb") as src:
        size = int.from_bytes(src.read(4),"big")
        ensure(0<size<=_HEADER_LIMIT, "断点索引大小异常")
        meta = decode(src.read(size).decode("utf8"))
        checksum = meta.pop("checksum")
        ensure(meta["schema"]==(_PCB_SCHEMA if pcb else _SCHEMA) and digest(meta)==checksum and meta["id"]==key and
               meta["project"]==project.name, "断点已变化或不属于当前项目")
        if summary:
            if pcb:
                return dict(_summary(meta),id=key,kind="pcb")
            return dict(_summary(meta),id=key)
        data = {}
        for name,length in meta["files"]:
            _filename(name)
            ensure(name not in data and type(length) is int and 0<=length<=32_000_000,
                   "保存点文件目录损坏")
            raw = src.read(length)
            ensure(len(raw)==length,"保存点文件不完整")
            data[name]=raw
        ensure(not src.read(1) and sum(map(len,data.values()))<=32_000_000 and
               len({k.casefold() for k in data})==len(data) and "Circuit.eprj3" in data and
               sum(k.endswith(".esch2") for k in data)==1 and digest(_hashes(data))==meta["sha256"],
               "保存点文件关联或摘要不符")
    if pcb:
        return meta, data, checksum
    job = meta["job"]
    actions, _ = plan(job)
    ensure(meta["actions"]==digest(actions) and meta["job_sha256"]==digest(job) and
           all(meta[k]==v for k,v in _description(actions,meta["index"]).items()), "断点计划已变化")
    _validate_receipt(job,meta["index"],meta["receipt"])
    return Snapshot(project,meta,data,checksum)


def listing(project):
    root=project/"checkpoints"
    if not root.exists():
        return []
    check_path(root,folder=True)
    items = []
    for path in (*root.glob("*.cps"), *root.glob("*.cpb")):
        try:
            item = _read(project,path.stem,summary=True,pcb=path.suffix==".cpb")
            items.append((path.stat().st_mtime_ns,item))
        except (KeyError, OSError, TypeError, ValueError, RecursionError):
            # Corrupt copies must not prevent reviewing other interrupted drawings.
            continue
    return [item for _,item in sorted(items,key=lambda row:row[0],reverse=True)]


def load(project,key):
    try:
        return _read(project,key)
    except (OSError, KeyError, TypeError, IndexError, RecursionError) as exc:
        raise ValueError("无法读取断点，请检查本机项目备份") from exc


class Storage:
    """One atomic pointer plus native file bytes per live drawing. Never amend the input."""
    def __init__(self, project, *, pcb=False):
        self.project, self.pcb = project, pcb
        self.key = token_hex(16)
        self.written = False

    def write(self, folder, actions, index, checkpoint, **metadata):
        data,sha,receipt = checkpoint
        ensure(digest(_hashes(data))==sha, "保存点内容不一致")
        ensure(sum(map(len,data.values()))<=32_000_000, "保存点文件超出容量")
        check_path(self.project,folder=True)
        (self.project/"checkpoints").mkdir(exist_ok=True)
        path=_path(self.project,self.key,pcb=self.pcb)
        if self.written:
            check_path(path)
        else:
            ensure(not path.exists() and not path.is_symlink(),"断点编号冲突")
        for name in data:
            _filename(name)
        meta = dict(schema=_PCB_SCHEMA if self.pcb else _SCHEMA,project=self.project.name,id=self.key,
                    name=folder.name,actions=digest(actions),receipt=receipt,sha256=sha,
                    files=[[k,len(v)] for k,v in data.items()],**metadata,
                    **_description([(s,) for s in actions] if self.pcb else actions,index))
        # Retain insertion order: it defines component placement order. The independent
        # action digest catches a reordering even if canonical object hashes still match.
        head=json.dumps(dict(meta,checksum=digest(meta)),separators=(",",":"),ensure_ascii=False,
                        allow_nan=False).encode("utf8")
        ensure(len(head)<=_HEADER_LIMIT,"断点资料超出容量")
        _replace(path,len(head).to_bytes(4,"big")+head+b"".join(data.values()))
        self.written=True

    def finish(self):
        if self.written:
            path=_path(self.project,self.key,pcb=self.pcb)
            check_path(path)
            path.rename(path.with_suffix(".done"))


class Journal(Storage):
    def __init__(self,project,context,*,legacy=False):
        super().__init__(project)
        self.context=context
        self.legacy=legacy

    def save(self, folder, job, actions, index, checkpoint):
        _validate_receipt(job,index,checkpoint[2])
        self.write(folder, actions, index, checkpoint, job=job, job_sha256=digest(job),
                   legacy=self.legacy, context=self.context)

def context(chat):
    """Whitelist selection evidence. Never persist user messages or pending operations."""
    data=dict(source=chat.view["preview"]["source"])
    if chat.automatic:
        data.update(study=chat.view["study"],reference=chat.profile["reference"],
                    connectors=chat.profile["connectors"],power=chat.power,modular=chat.modular,
                    dual=chat.dual,converter=chat.converter)
    return data


@dataclass
class Snapshot:
    project: Path
    meta: dict
    data: dict
    checksum: str
    selected: Path | None = None

    def approval(self, revision):
        return digest([revision,self.project.name,self.checksum])

    def preview(self,chat):
        from .assistant import preview_sheet
        meta=self.meta
        chat.project=meta["job"]["project_id"]
        chat.job=meta["job"]
        chat.stage="checkpoint"
        chat.checkpoint=self
        chat.view=dict(checkpoint=_summary(meta),preview=preview_sheet(chat.job,meta["context"]["source"]),
                       approval=self.approval(chat.revision))
        chat.note("将从保存点打开独立副本。请核对已完成内容和下一步，恢复后先暂停。"+
                  ("旧版图纸仅恢复绘图进度，缺失的选型原件不能补造。" if meta["legacy"] else ""))

    def execute(self, chat, approval):
        from .drawing import store, reopen
        from .live_control import current
        from .visual import perform
        from .workspace import restore
        ensure(current.get() and current.get().journal and chat.integrated and chat.allow_eda and
               approval==chat.view["approval"]==self.approval(chat.revision),
               "需要在插件确认当前保存点")
        chat.revise_preview()
        chat.stage="failed"
        fresh=inspect_legacy(self.project,self.selected) if self.selected else load(self.project,self.meta["id"])
        ensure(self.checksum==fresh.checksum and fresh.data==self.data,"断点已更新，请重新选择")
        meta=fresh.meta
        chat.job=job=meta["job"]
        actions,routes=plan(job)
        ctx=meta["context"]
        if "study" in ctx:
            chat.automatic=True
            chat.profile=dict(name=job["name"],parameters=ctx["study"].get("spec",{}),
                              reference=ctx["reference"],connectors=ctx["connectors"])
            chat.view["study"]=ctx["study"]
            chat.power,chat.modular=ctx["power"],ctx["modular"]
            chat.dual,chat.converter=ctx["dual"],ctx["converter"]
        chat.view.pop("checkpoint")
        chat.checkpoint=None
        project=restore(fresh.data,meta["sha256"])
        if meta["legacy"]:
            from .stage_proof import prove
            ensure(prove(project.folder,job,meta["index"])==meta["receipt"],"恢复后图页与端点身份不符")
        version=project.check_host()
        store(project.folder,"drawing.json",job)
        store(project.folder,"routes.json",routes)
        project,receipt=perform(project,job,actions,receipt=meta["receipt"],
                                start=meta["index"],expected=meta["sha256"])
        store(project.folder,"receipt.json",receipt)
        return reopen(project,job,receipt,version)


def _reference(project,job):
    """The independent reference must already exist in the chosen project's notebook."""
    from .project_store import ProjectStore
    data=ProjectStore(project.parent)._read(project)
    pins={ref:[row["code"],*row["pins"]] for ref,row in job["oracle"].items()}
    for thread in data["threads"]:
        for event in thread["events"]:
            for decision in event["decision"]:
                prefix="逐脚依据 · "
                if decision.startswith(prefix):
                    source=decision[len(prefix):]
                    ref=dict(schema="copperpact.expected.v1",project_id=job["project_id"],
                             source=source,pins=pins)
                    if digest(ref)==job["expected"]:
                        return source
    raise ValueError("当前项目中未找到这张图的独立逐脚依据")


def inspect_legacy(project, selected):
    """Read-only import. No path, progress count or executable instruction comes from the UI."""
    from .stage_proof import infer, prove
    path=Path(selected)
    ensure(path.is_absolute() and path.parts[-2:]==("Circuit","Circuit.eprj3"),"请选未完成图纸的 Circuit.eprj3")
    folder=run_folder(path.parent.parent)
    check_path(path)
    ensure(path==folder/"Circuit"/"Circuit.eprj3" and not any((folder/name).exists() for name in
           ("report.json","receipt.json","proposal.json","selection.json")), "请选择原始未完成的新建单页图")
    for name in ("drawing.json","routes.json"):
        check_path(folder/name,limit=_HEADER_LIMIT)
    job=decode((folder/"drawing.json").read_text("utf8"))
    source=_reference(project,job)
    actions,routes=plan(job)
    expected=decode('{"routes":'+(folder/"routes.json").read_text("utf8")+'}')
    ensure(digest(expected)==digest(dict(routes=routes)),"原始接线计划与图纸不符")
    data=files_of(folder)
    index=infer(folder,job)
    receipt=prove(folder,job,index)
    _validate_receipt(job,index,receipt)
    ensure(files_of(folder)==data, "文件在核对期间已变化")
    meta=dict(project=project.name,job=job,actions=digest(actions),name=folder.name,
              legacy=True,context=dict(source=source),receipt=receipt,sha256=digest(_hashes(data)),
              **_description(actions,index))
    return Snapshot(project,meta,data,digest(meta),path)


def main():
    """Archive a previously inspected legacy save without starting the editor."""
    import argparse
    from .project_store import ProjectStore
    parser=argparse.ArgumentParser(description="只读核对旧版半成品，按外部确认的两项摘要保存项目断点")
    parser.add_argument("--project",required=True)
    parser.add_argument("--drawing",required=True,type=Path)
    parser.add_argument("--plan-sha256",required=True)
    parser.add_argument("--files-sha256",required=True)
    parser.add_argument("--archive",action="store_true")
    args=parser.parse_args()
    store=ProjectStore(Path(".local/projects"))
    project=store.directory(args.project)
    store.check(args.project,store.load(args.project)["version"])
    folder=run_folder(args.drawing)
    snap=inspect_legacy(project,folder/"Circuit"/"Circuit.eprj3")
    meta=snap.meta
    ensure(digest(meta["job"])==args.plan_sha256 and meta["sha256"]==args.files_sha256,
           "外部提供的清单或保存文件摘要不符")
    print(json.dumps(_summary(meta),ensure_ascii=False))
    if args.archive:
        journal=Journal(project,meta["context"],legacy=True)
        journal.save(folder,meta["job"],plan(meta["job"])[0],meta["index"],
                     (snap.data,meta["sha256"],meta["receipt"]))
        ensure(load(project,journal.key).data==snap.data, "断点回读不符")
        print("已保存到当前项目，未启动 EDA")


if __name__=="__main__":
    main()
