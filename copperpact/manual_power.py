"""Hand off a fresh copy, then admit only reviewed native label translations."""
from copy import deepcopy
import math

from .contract import digest
from .drawing import invoke, reopen, store
from .pageguard import page_state
from .placement import attributes
from .preservation import check_saved, protected_edits
from .rail_change import page
from .revision import snapshot
from .sheet import ensure, sheet_content
from .terminals import saved_guard, check_clearance
from .visual import region
from .workspace import clone, files_of, fingerprint


def restore_marks(chat,job,obs,folder,source):
    """Reconstruct label protection from native coordinates, never a client flag."""
    reference = dict(source=source,pins={ref:[part["code"],*part["pins"]] for ref,part in job["oracle"].items()})
    expected = dict(schema="copperpact.expected.v1",project_id=job["project_id"],**reference)
    ensure(digest(expected)==job["expected"],"恢复时独立预期不匹配")
    chat.profile["reference"] = reference
    if job["page"].get("style")!="functional.v3":
        return
    guard = saved_guard(folder,obs)
    by_ref = {p["ref"]:p["primitive"] for p in obs["parts"]}
    protected = []
    for p in job["parts"].values():
        x,y = p["at"]
        original = attributes(p,job["page"]["shapes"][p["code"]])
        current = guard["attributes"].get(by_ref[p["ref"]],{})
        if any(current.get(k,{}).get("offset")!=[u-x,v-y] for k,(u,v) in zip(("Designator","Name"),original)):
            protected.append(p["ref"])
    if protected:
        chat.view["protected_refs"] = sorted(protected)


def translations(before,after,refs,locked):
    ensure(before.keys()==after.keys(),"手工版图元增删，停止合并")
    shifts = []
    for owner,group in before.items():
        other = after[owner]
        if digest(group)==digest(other):
            continue
        ensure(owner in refs and owner not in locked and group.keys()==other.keys(),
               "手工版改变了导线、锁定对象或图页结构")
        for ident,(head,old) in group.items():
            header,new = other[ident]
            if digest([head,old])==digest([header,new]):
                continue
            key = old.get("key")
            # Moving visible text in LCEDA can also reassign its local display order.
            # Disclose both values. The subsequent native comparison keeps the new one.
            original = dict(new,x=old.get("x"),y=old.get("y"))
            order = {}
            if old.get("zIndex")!=new.get("zIndex"):
                levels = [old.get("zIndex"),new.get("zIndex")]
                ensure(all(type(i) is int and 0<=i<=len(group) for i in levels),"标注层次超出局部范围")
                original["zIndex"] = levels[0]
                order["levels"] = levels
            ensure(head==header and head["type"]=="ATTR" and key in ("Designator","Name")
                   and old.get("parentId")==owner and old.get("valueVisible") is True
                   and digest(original)==digest(old),
                   "仅可调整可见位号或名称的位置，请核对 "+refs[owner])
            a,b = ([row.get("x"),row.get("y")] for row in (old,new))
            ensure(a!=b and all(type(x) in (int,float) and math.isfinite(x) for x in a+b)
                   and 0<=b[0]<=1150 and 0<=b[1]<=815,"标注位置超出支持范围")
            shifts.append(dict(ref=refs[owner],key=key,old=a,at=b,**order))
    ensure(shifts,"未发现已保存的标注移动")
    return shifts


def prepare(chat,kind):
    saved = chat.saved
    root = saved["folder"]
    job,obs,receipt,sha = snapshot(root)
    ensure(sha==saved["sha256"] and digest(job)==saved["job_sha256"],"核验版已变化")
    change = dict(kind=kind,base=sha,job=digest(job),receipt=digest(receipt))
    if kind=="manual_open":
        ensure(chat.hand is None,"已有手工副本待核对")
        note = "仅打开独立手工副本。请只拖动器件位号或名称，保存后回到本对话输入「核对手改」。"
    else:
        ensure(kind=="manual_read" and chat.hand is not None,"没有待核对的手工副本")
        folder = chat.hand
        current = fingerprint(folder)
        original,edited = files_of(root),files_of(folder)
        ensure(original.keys()==edited.keys() and all(original[k]==edited[k] for k in original
               if not k.endswith((".esch2",".eprj3"))),"手工版存在其他文件变更")
        refs = {v:k for k,v in receipt["ids"].items()}
        changes = translations(page(root,obs["page"]),page(folder,obs["page"]),refs,
                               saved_guard(root,obs)["locked"])
        ensure(fingerprint(folder)==current,"核对期间手工副本发生变化")
        change.update(source=folder.name,current=current,moves=changes)
        note = "保留手工标注（坐标单位 10 mil）"+"、".join(
            f"{m['ref']} {m['key']} {m['old']} → {m['at']}"+
            (f" 显示层次 {m['levels'][0]} → {m['levels'][1]}" if "levels" in m else "") for m in changes)
        note += "。缩略图只示意电气连接。确认后在另一副本重开核验。"
    return change,note


def resume_copy(chat,path):
    """Only the engine operator may identify a separate local source at startup."""
    from .workspace import run_folder
    ensure(chat.saved and chat.power and chat.foreground and not chat.modular and chat.hand is None,
           "手工副本需要已恢复的前台反馈电源图")
    folder = run_folder(path)
    ensure(folder!=run_folder(chat.saved["folder"]),"手工副本与基线不能相同")
    chat.hand = folder
    try:
        _,note = prepare(chat,"manual_read")
    except Exception:
        chat.hand = None
        raise
    chat.note(f"已定位本机手工副本 {folder.name}。输入「核对手改」预览后再确认。"+note)


def plan(chat,text):
    command = text.strip().rstrip("。")
    if command not in ("打开手工副本","核对手改","放弃合并"):
        ensure(chat.hand is None,"请先输入「核对手改」或「放弃合并」，不会清除手工副本")
        return False
    ensure(chat.foreground and chat.allow_eda and not chat.modular,"需使用前台电源工程")
    chat.history.append(dict(role="user",text=text))
    if command=="放弃合并":
        chat.hand = None
        chat.note("保留手工副本，后续从原核验版继续。")
        return True
    change,note = prepare(chat,"manual_open" if command=="打开手工副本" else "manual_read")
    chat.pending = change
    chat.view.pop("output",None)
    chat.view.update(edit=note,approval=digest(change))
    chat.note(note)
    chat.stage = "preview"
    return True


def execute(chat,approval):
    change,_ = prepare(chat,chat.pending["kind"])
    ensure(change==chat.pending and approval==digest(change),"手工版确认过期")
    saved = chat.saved
    root = saved["folder"]
    job,obs,receipt,sha = snapshot(root)
    ensure(sha==change["base"] and digest(job)==change["job"] and digest(receipt)==change["receipt"],
           "手工调整的基线已改变")
    if change["kind"]=="manual_open":
        project = clone(root,sha)
        project.check_host()
        with project.opened(visible=True):
            state = invoke(project,"focus",board=None,region=region(job))
            ensure(state["page"]==receipt["page"],"手工副本图页身份不符")
            project.handoff = True
        chat.hand = project.folder
        chat.stage = "verified"
        chat.view = deepcopy(saved["power_view"])
        chat.view.pop("output",None)
        chat.note(f"已交接 {project.folder.name}。只调整位号或名称的位置，保存后输入「核对手改」。"
                  "输入「放弃合并」可回到原核验版。")
        return None
    folder = chat.hand
    project = clone(folder,change["current"])
    version = project.check_host()
    retained = page_state(folder,obs["page"])
    store(project.folder,"receipt.json",receipt)
    store(project.folder,"manual.json",change)
    project.verify_visible = True
    report = reopen(project,deepcopy(job),receipt,version,capture=True,retained=retained,
                    sources=[(root,sha),(folder,change["current"])])
    ensure(report["consistent"] and report["observation_identity"]=="matched","手工图页核验失败")
    actual,now,ids,_ = snapshot(project.folder)
    ensure(actual==job and ids==receipt,"手工版改变了器件或图页身份")
    check_saved(sheet_content(obs),sheet_content(now))
    guard = saved_guard(project.folder,now)
    protected_edits(page_state(root,obs["page"]),retained,saved_guard(root,obs),guard)
    check_clearance(actual,now,guard)
    chat.view = deepcopy(saved["power_view"])
    chat.view["protected_refs"] = sorted(set(saved["power_view"].get("protected_refs",[])) |
                                         {m["ref"] for m in change["moves"]})
    chat.note("已重新核对手工标注，后续修改将保留这些位置。")
    chat.hand = None
    return report
