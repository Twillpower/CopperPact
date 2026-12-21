"""Compare a hand-edited copy with the last verified electrical design."""
from copy import deepcopy
import math

from .contract import decode, digest
from .drawing import invoke, reopen, store
from .pageguard import page_state
from .placement import attributes
from .preservation import check_saved, protected_edits
from .rail_change import page
from .revision import normalized, snapshot
from .sheet import ensure, sheet_content
from .terminals import edges, saved_guard, check_clearance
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
    protected = protected_refs(job)
    if job.get("retained_wires"):
        live = {w["id"]:digest(edges(w["line"])) for w in obs["wires"]}
        ensure(all(live.get(key)==entry["geometry"] for key,entry in job["retained_wires"].items()),
               "恢复的手调导线与原生几何不符")
    ensure(protected<=by_ref.keys(),"手调对象与实际位号不符")
    for p in job["parts"].values():
        x,y = p["at"]
        original = attributes(p,job["page"]["shapes"][p["code"]])
        current = guard["attributes"].get(by_ref[p["ref"]],{})
        if any(current.get(k,{}).get("offset")!=[u-x,v-y] for k,(u,v) in zip(("Designator","Name"),original)):
            protected.add(p["ref"])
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
            body = ident==owner and head["type"]=="COMPONENT"
            label = (head["type"]=="ATTR" and key in ("Designator","Name") and
                     old.get("parentId")==owner and old.get("valueVisible") is True)
            ensure(head==header and (label or body and not order)
                   and digest(original)==digest(old),
                   "仅可平移器件或可见标注，请核对 "+refs[owner])
            a,b = ([row.get("x"),row.get("y")] for row in (old,new))
            ensure(a!=b and all(type(x) in (int,float) and math.isfinite(x) for x in a+b)
                   and 0<=b[0]<=1150 and 0<=b[1]<=815,"标注位置超出支持范围")
            shifts.append(dict(ref=refs[owner],key="器件" if body else key,old=a,at=b,**order))
    return shifts


def editor_defaults(before,after,parts,refs):
    """Validate metadata materialized by native drags, only on the moving body.

    Normalize a throwaway comparison copy. Retain the original saved payload
    in the approval fingerprint and compare it in full when the copy reopens.
    """
    comparison = deepcopy(after)
    notes = {}
    for owner,ref in refs.items():
        source,group = before[owner],comparison[owner]
        ensure(group.keys()==source.keys(),"器件子项身份变化 "+ref)
        old,new = source[owner][1],group[owner][1]
        if [new.get("x"),new.get("y")]==[old.get("x"),old.get("y")]:
            continue
        changes = []
        attrs = new.get("attrs",{})
        prior = old.get("attrs",{})
        if attrs.get("DeviceName")!=prior.get("DeviceName"):
            devices = [row["value"] for h,row in source.values() if h["type"]=="ATTR"
                       and row.get("key")=="Device" and row.get("parentId")==owner]
            ensure(len(devices)==1 and "DeviceName" in prior and prior["DeviceName"] is None and
                   type(attrs.get("DeviceName")) is str and decode(attrs["DeviceName"])==
                   dict(name=parts[ref]["binding"]["name"],uuid=devices[0],source=""),
                   "器件显示名称或本地身份不符 "+ref)
            attrs["DeviceName"] = None
            changes.append("器件显示名")
        if "isSwitchClose" not in prior and attrs.get("isSwitchClose") is False:
            del attrs["isSwitchClose"]
            changes.append("默认开关标记")
        for ident,(head,row) in group.items():
            key = row.get("key")
            if head["type"]!="ATTR" or key not in ("Device","Symbol") or row.get("parentId")!=owner:
                continue
            original = source[ident][1]
            if row.get("valueVisible") or row.get("keyVisible"):
                continue
            if "strikeout" not in original and row.get("strikeout") is False:
                del row["strikeout"]
                changes.append(key+" 默认字形")
            a,b = original.get("zIndex"),row.get("zIndex")
            if a!=b:
                ensure(type(a) is type(b) is int and 0<=b<=len(group),"器件属性层次异常")
                row["zIndex"] = a
                changes.append(f"{key} 层次 {a} → {b}")
        if changes:
            notes[ref] = changes
    return comparison,notes


def wire_defaults(owner,source,group):
    """Compare editor-created empty attributes on a disposable copy only."""
    changed = []
    old,new = source[owner][1],group[owner][1]
    if old.get("groupId")=="" and "groupId" not in new:
        new["groupId"] = ""
        changed.append("空分组")
    added = {k for k in group.keys()-source.keys() if group[k][0]["type"]!="LINE"}
    if added:
        empty = dict.fromkeys("x y rotation color fontFamily fontSize fontWeight italic underline align "
                              "keyVisible valueVisible fillColor".split())
        empty.update(parentId=owner,key="Relevance",value="[]",zIndex=0,yAxisDirection="up")
        if len(added)==2:
            labels = [k for k in added if group[k][1].get("key")=="NET"]
            ensure(len(labels)==1 and all(h["type"]=="LINE" for k,(h,_) in source.items() if k!=owner),
                   "原线组已有属性或新增网标不唯一")
            tag = labels[0]
            head,label = group.pop(tag)
            added.remove(tag)
            # On a flag-fed wire LCEDA adds a blank label at a segment midpoint.
            # Check the exact child schema and local stacking order, not just value.
            ident, = added
            lines = [v for h,v in group.values() if h["type"]=="LINE"]
            x,y = label.get("x"),label.get("y")
            ensure(head==dict(type="ATTR",id=tag) and digest(group[ident][1])==digest(empty)
                   and type(x) in (int,float) and type(y) in (int,float)
                   and digest(label)==digest(dict(empty,key="NET",value="",keyVisible=False,
                                    valueVisible=True,zIndex=len(lines)+1,x=x,y=y))
                   and any(2*x==v["startX"]+v["endX"] and 2*y==v["startY"]+v["endY"] for v in lines),
                   "导线新增网标非空或位置、层次异常")
            changed.append("空网标")
        ensure(len(added)==1 and not any(row.get("key")=="Relevance" for _,row in source.values()),
               "导线子项重复或增加")
        ident, = added
        head,row = group.pop(ident)
        if row.get("zIndex")!=0:
            # Reference-point moves can number WIRE, its LINEs, Relevance,
            # then NET locally. Compare on a copy. Reopen checks the actual
            # saved group, including the new order and hidden attribute.
            labels = [k for k,(h,_) in group.items() if h["type"]=="ATTR"]
            ensure(len(labels)==1 and labels[0] in source and
                   all(h["type"]=="LINE" for k,(h,_) in group.items() if k not in (owner,labels[0])),
                   "手调导线没有唯一原网标")
            key = labels[0]
            previous,current = source[key][1],group[key][1]
            a,b = previous.get("zIndex"),current.get("zIndex")
            ensure(previous.get("parentId")==owner and previous.get("key")=="NET"
                   and previous.get("valueVisible") is True and previous.get("locked") is False
                   and type(a) is type(b) is int and a>=0 and b==len(group),
                   "导线网标层次或身份异常")
            empty["zIndex"] = b-1
            current["zIndex"] = a
            changed.append(f"网标层次 {a} → {b}")
        ensure(head==dict(type="ATTR",id=ident) and digest(row)==digest(empty),"导线新增非空关联或网标")
        changed.append("空关联")
    return changed


def protected_refs(job):
    touched = set(job.get("retained_refs",[]))
    for saved in job.get("retained_wires",{}).values():
        touched.update(saved["refs"])
    return touched


def line_geometry(group,owner):
    lines,other = [],{}
    styles = {}
    for ident,(head,row) in group.items():
        if head["type"]!="LINE":
            other[ident] = (head,row)
            continue
        style = dict(row)
        ensure(head==dict(type="LINE",id=ident) and style.get("lineGroup")==owner,
               "线段身份或所属线组不符")
        for key in ("startX","startY","endX","endY"):
            v = style.pop(key)
            ensure(type(v) in (float,int) and math.isfinite(v) and v%5==0,"线段不在网格")
            lines.append(v)
        styles[ident] = digest(style)
    ensure(lines,"线组已清空")
    return lines,other,styles


def wire_change(owner,before,after,original):
    # LCEDA may split one segment into three and regenerate their child IDs.
    # Only an unambiguous single style can be carried to those new children.
    a,left,old = line_geometry(before,owner)
    group = deepcopy(after)
    b,_,new = line_geometry(group,owner)
    defaults = wire_defaults(owner,before,group)
    right = {k:v for k,v in group.items() if k not in new}
    ensure(digest(left)==digest(right) and edges(a)==edges(original) and edges(a)!=edges(b),
           "导线主对象、网标变化或几何未改变")
    if old!=new:
        ensure(old.keys()!=new.keys() and len(set(old.values())|set(new.values()))==1,
               "线段样式或锁定发生变化")
        defaults.append(f"重建线段，{len(old)} 段 → {len(new)} 段")
    return a,b,defaults


def project_edits(job,obs,before,after,locked):
    """Predict the complete readback before opening any copy in the host."""
    ensure(before.keys()==after.keys(),"手工版图元增删，停止合并")
    result,expected = deepcopy(job),deepcopy(obs)
    refs = {p["primitive"]:p["ref"] for p in obs["parts"]}
    parts = {p["ref"]:p for p in result["parts"].values()}
    rows = {p["ref"]:p for p in expected["parts"]}
    wires = {w["id"]:w for w in expected["wires"]}
    def fixed(groups):
        return {k:g for k,g in groups.items() if k not in wires}
    comparison,notes = editor_defaults(fixed(before),fixed(after),parts,refs)
    moves = translations(fixed(before),comparison,refs,locked)
    for m in moves:
        if m["key"]!="器件":
            continue
        ref = m["ref"]
        if ref in notes:
            m["defaults"] = notes[ref]
        p = rows[ref]
        ensure(p["at"]==parts[ref]["at"]==m["old"],"器件原点不一致")
        dx,dy = (b-a for a,b in zip(m["old"],m["at"]))
        p["at"] = parts[ref]["at"] = m["at"]
        p["points"] = [[x+dx,y+dy] for x,y in p["points"]]
    pins = {tuple(pt):(p["ref"],i) for p in obs["parts"] for i,pt in enumerate(p["points"],1)}
    retained = result.setdefault("retained_wires",{})
    for owner,w in wires.items():
        if digest(before[owner])==digest(after[owner]):
            continue
        ensure(owner not in locked,"导线已锁定")
        a,b,defaults = wire_change(owner,before[owner],after[owner],w["line"])
        touched = {pins[p] for pair in edges(a) for p in pair if p in pins}
        ensure(touched,"导线无可追溯的器件端点")
        w["line"] = b
        attached = sorted({ref for ref,i in touched})
        retained[owner] = dict(refs=attached,geometry=digest(edges(b)))
        points = "、".join(f"{ref}.{i}" for ref,i in sorted(touched))
        moves.append(dict(ref=points,key="导线 "+w["net"],old=a,at=b,defaults=defaults,wire=owner))
    ensure(moves,"未发现已保存的位置调整")
    affected = check_saved(sheet_content(obs),sheet_content(expected),allow_junctions=True)
    ensure(not affected.intersection(locked),"涉及锁定器件或导线")
    # Keep this veto bound to the verified job across engine restarts and
    # subsequent electrical revisions, even when relative label offsets match.
    result["retained_refs"] = sorted(set(job.get("retained_refs",[])) |
                                     {m["ref"] for m in moves if "wire" not in m})
    return result,expected,moves


def reviewed(root,folder,job,obs):
    guard = saved_guard(root,obs)
    result,expected,moves = project_edits(job,obs,page(root,obs["page"]),page(folder,obs["page"]),
                                          guard["locked"])
    now = saved_guard(folder,expected)
    protected_edits(page_state(root,obs["page"]),page_state(folder,obs["page"]),guard,now)
    check_clearance(result,expected,now)
    return result,expected,moves


def prepare(chat,kind,*,render=False):
    saved = chat.saved
    root = saved["folder"]
    job,obs,receipt,sha = snapshot(root)
    ensure(sha==saved["sha256"] and digest(job)==saved["job_sha256"],"核验版已变化")
    change = dict(kind=kind,base=sha,job=digest(job),receipt=digest(receipt))
    if kind=="manual_open":
        ensure(chat.hand is None,"已有手工副本待核对")
        note = "仅打开独立手工副本。可平移器件、标注或调整原导线，保持接线，保存后输入「核对手改」。"
    else:
        ensure(kind=="manual_read" and chat.hand is not None,"没有待核对的手工副本")
        folder = chat.hand
        current = fingerprint(folder)
        original,edited = files_of(root),files_of(folder)
        ensure(original.keys()==edited.keys() and all(original[k]==edited[k] for k in original
               if not k.endswith((".esch2",".eprj3"))),"手工版存在其他文件变更")
        target,expected,changes = reviewed(root,folder,job,obs)
        ensure(fingerprint(folder)==current,"核对期间手工副本发生变化")
        change.update(source=folder.name,current=current,moves=changes,target=digest(target),
                      retained_refs=target["retained_refs"],retained_wires=target["retained_wires"],
                      geometry=digest(normalized(sheet_content(expected))))
        if render:
            from .assistant import preview_sheet
            chat.view["preview"] = preview_sheet(target,chat.profile["reference"]["source"],observed=expected)
        note = "保留手调（坐标单位 10 mil）"+"、".join(
            f"{m['ref']} {m['key']} {m['old']} → {m['at']}"+
            (f" 显示层次 {m['levels'][0]} → {m['levels'][1]}" if "levels" in m else "")+
            (" 编辑器补写 "+"、".join(m["defaults"]) if m.get("defaults") else "") for m in changes)
        note += "。确认后在另一副本重开核验。"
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
    change,note = prepare(chat,"manual_open" if command=="打开手工副本" else "manual_read",render=True)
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
        chat.note(f"已交接 {project.folder.name}。可平移器件、标注和调整原导线，保存后输入「核对手改」。"
                  "输入「放弃合并」可回到原核验版。")
        return None
    folder = chat.hand
    project = clone(folder,change["current"])
    version = project.check_host()
    retained = page_state(folder,obs["page"])
    store(project.folder,"receipt.json",receipt)
    store(project.folder,"manual.json",change)
    project.verify_visible = True
    target = dict(deepcopy(job),retained_refs=change["retained_refs"],retained_wires=change["retained_wires"])
    report = reopen(project,target,receipt,version,capture=True,retained=retained,
                    sources=[(root,sha),(folder,change["current"])])
    ensure(report["consistent"] and report["observation_identity"]=="matched","手工图页核验失败")
    actual,now,ids,_ = snapshot(project.folder)
    ensure(digest(actual)==change["target"] and ids==receipt and
           digest(normalized(sheet_content(now)))==change["geometry"],"手工版重开结果与预览不符")
    check_saved(sheet_content(obs),sheet_content(now),allow_junctions=True)
    guard = saved_guard(project.folder,now)
    protected_edits(page_state(root,obs["page"]),retained,saved_guard(root,obs),guard)
    check_clearance(actual,now,guard)
    from .assistant import preview_sheet
    chat.job = actual
    chat.view = deepcopy(saved["power_view"])
    chat.view["preview"] = preview_sheet(actual,chat.profile["reference"]["source"],observed=now)
    chat.view["protected_refs"] = sorted(set(saved["power_view"].get("protected_refs",[])) |
                                         protected_refs(actual))
    chat.note("已重新核对器件和导线，后续修改将保留手调位置。")
    chat.hand = None
    return report
