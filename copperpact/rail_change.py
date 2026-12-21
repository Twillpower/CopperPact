"""Reassign verified power stubs or an entire exclusive supply tree."""
from collections import Counter
from copy import deepcopy

from .contract import digest
from .drawing import invoke, reopen, store
from .native_locks import check_writable
from .pageguard import page_groups
from .revision import snapshot
from .sheet import design_check, ensure, leads, sheet_content
from .terminals import edges, saved_guard
from .workspace import clone, files_of, fingerprint


def targets(old, updated):
    before = old["parts"]["ldo"]["pins"][0]
    after = updated["parts"]["ldo"]["pins"][0]
    ensure({before,after}=={"VIN","VHI"},"新工况没有产生可执行的供电路径变化")
    trial = deepcopy(old)
    for field in ("design","library","expected"):
        trial[field] = updated[field]
    pins = []
    for role,index in (("ldo",0),("ldo",2),("ldoin",0)):
        part = trial["parts"][role]
        ref = part["ref"]
        ensure(part["pins"][index]==trial["oracle"][ref]["pins"][index]==before,"原图的 LDO 供电不一致")
        part["pins"][index] = trial["oracle"][ref]["pins"][index] = after
        pins.append([ref,index])
    ensure(trial==updated,"路径改版涉及其他引脚、器件、封装或布局")
    ensure(not set(old.get("retained_refs",[])).intersection(ref for ref,_ in pins),
           "供电改接与手调器件或导线冲突，请从未冲突的核验版继续")
    return before,after,pins


def page(folder,page_id):
    raw, = [v for k,v in files_of(folder).items() if k.endswith(".esch2")]
    return page_groups(raw,page_id)


def label_style(root, attr, key):
    # EDA 4.1 materializes inherited flag text at the symbol anchor plus
    # ten units and assigns local label layers on modify. Predict the
    # exact payload before approval. Never mask differences on readback.
    if key=="NET":
        attr["zIndex"] = 3
        return
    ensure(root["rotation"]==0 and not root["isMirror"] and root["yAxisDirection"]=="up"
           and attr["align"]=="CENTER_BOTTOM" and attr["valueVisible"]==(key=="Name"),
           "不支持此电源标志的方向或标签样式")
    style = dict(x=root["x"],y=root["y"]+10,rotation=0,strikeout=False)
    ensure(all(attr.get(k) is None or attr[k]==v for k,v in style.items()),"电源标志已自定义排版")
    attr.update(style,zIndex=4 if key=="Name" else 5)


def edits(groups,obs,expected,old,new,pins):
    # Resolve by the observed physical pin, not by searching for a matching rail name.
    points = {(p["ref"],i):tuple(xy) for p in obs["parts"] for i,xy in enumerate(p["points"])}
    parts = {p["ref"]:p for p in expected["parts"]}
    wires = {w["id"]:w for w in expected["wires"]}
    links = {i:[p for edge in edges(w["line"]) for p in edge] for i,w in wires.items()}
    owners,fields,protected = set(),[],set()
    wanted = {points[ref,index] for ref,index in pins}
    ensure(len(wanted)==len(pins) and len(set(points.values()))==len(points),"改接引脚重合")
    for ref,index in pins:
        start = points[ref,index]
        part = parts[ref]
        ensure(part["pins"][index]==old,"原生引脚网络已变化")
        part["pins"][index] = new
        matches = [k for k,v in links.items() if start in v]
        ensure(len(matches)==1,"供电引脚缺少唯一线组")
        wire = matches[0]
        protected.update((part["primitive"],wire))
        nodes = links[wire]
        degree = Counter(nodes)
        leaves = {p for p in degree if degree[p]==1}
        attached = set(degree).intersection(points.values())
        ensure(start in leaves and not any(set(degree).intersection(v) for k,v in links.items() if k!=wire),
               "改接涉及外部接点或引脚位于分支内部")
        if len(attached)>1:
            # A named wire can move atomically only when ALL of its terminals
            # are the requested loads. Validate the unedited graph first.
            ensure(leaves==attached==wanted and len(leaves)>=3 and
                   any(n>=3 for n in degree.values()),"分支含非目标引脚或悬空端，停止改接")
            if wire in owners:
                continue
            leads(obs)
            ensure(wires[wire]["net"]==old,"分支没有唯一原网名")
        else:
            ensure(len(leaves)==2 and max(degree.values())<=2,"改接涉及未识别分支")
        ends = sorted(leaves-{start})
        if wires[wire]["net"]:
            ensure(wires[wire]["net"]==old,"导线网标冲突")
            owner,keys = wire,["NET"]
            wires[wire]["net"] = new
        else:
            flags = [k for k,g in groups.items() if g[k][0]["type"]=="COMPONENT"
                     and (g[k][1].get("x"),g[k][1].get("y"))==ends[0]]
            ensure(len(flags)==1,"电源标志身份不唯一")
            owner,keys = flags[0],["Global Net Name","Name"]
            ensure(owner not in {p["primitive"] for p in obs["parts"]},"电源标志与实体器件重叠")
        ensure(owner not in owners,"重复的供电标记")
        owners.add(owner)
        for key in keys:
            found = [(i,r) for i,(h,r) in groups[owner].items()
                     if h["type"]=="ATTR" and r.get("parentId")==owner and r.get("key")==key]
            ensure(len(found)==1 and found[0][1].get("value")==old,"网名与预期不符 "+key)
            ident,item = found[0]
            item["value"] = new
            label_style(groups[owner][owner][1],item,key)
            if len(attached)>1:
                # The editor orders NET after WIRE and its segments. A hidden
                # Relevance added by a manual move does not count as a segment.
                item["zIndex"] = len(nodes)//2+2
            fields.append(dict(owner=owner,id=ident,key=key))
    return fields,protected|owners


def refeed(saved,updated,approval=None, *, foreground=False,negotiate=False):
    root = saved["folder"]
    old,obs,receipt,sha = snapshot(root)
    ensure(sha==saved["sha256"] and digest(old)==saved["job_sha256"] and
           not design_check(updated),"源图或提案已变化")
    before,after,pins = targets(old,updated)
    if old.get("retained_wires"):
        live = {w["id"]:digest(edges(w["line"])) for w in obs["wires"]}
        ensure(all(live.get(key)==entry["geometry"] for key,entry in old["retained_wires"].items()),
               "改接前手调导线与原生几何不符")
    groups = page(root,obs["page"])
    expected = deepcopy(sheet_content(obs))
    fields,protected = edits(groups,obs,expected,before,after,pins)
    overlap = sorted(protected.intersection(old.get("retained_wires",{})))
    ensure(not overlap or negotiate,"目标供电导线已有手调，停止改接")
    guard = saved_guard(root,obs)
    check_writable(guard,protected)
    # Compare all groups, including target labels, to the precomputed payload.
    retained = {k:digest(v) for k,v in groups.items()}
    change = dict(kind="refeed",base=sha,input_sha256=digest(old),target_sha256=digest(updated),
                  observed=digest(obs),native=digest(guard),retained_sha256=digest(retained),
                  before=before,after=after,fields=fields,pins=[f"{k}.{n+1}" for k,n in pins])
    if overlap:
        wires = {w["id"]:edges(w["line"]) for w in obs["wires"]}
        points = {tuple(p["points"][i]):f"{ref}.{i+1}" for ref,i in pins
                  for p in obs["parts"] if p["ref"]==ref}
        conflicts = {}
        for key in overlap:
            ends = {tuple(pt) for edge in wires[key] for pt in edge}
            matched = [pin for pt,pin in points.items() if pt in ends]
            ensure(matched,"手调供电线缺少目标端点")
            conflicts[key] = "、".join(sorted(matched))
        change.update(conflicts=conflicts,policy="labels-only")
    token = digest(change)
    if approval is None:
        return change,token
    ensure(token==approval,"供电改图预览过期")
    project = clone(root,sha)
    version = project.check_host()
    ensure(fingerprint(root)==sha,"原图已变化")
    store(project.folder,"drawing.json",updated)
    store(project.folder,"proposal.json",change)
    if foreground:
        from .visual import perform
        action = ("调整供电连接","refeed",dict(fields=fields,before=before,after=after))
        project,result = perform(project,updated,[action],receipt)
    else:
        with project.opened():
            result = invoke(project,"refeed",ids=receipt["ids"],fields=fields,before=before,after=after)
    ensure(result==receipt,"图页或器件身份被改动")
    store(project.folder,"receipt.json",result)
    return reopen(project,updated,result,version,retained=retained,expected=expected,sources=[(root,sha)])
