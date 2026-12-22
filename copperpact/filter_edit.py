"""Plan and verify a local two-branch boost filter change on a managed page."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import re

from . import filter_clearance
from .contract import digest
from .drawing import reopen, store
from .library import Project, search, symbol_shapes
from .native_locks import check_writable
from .pageguard import page_state
from .placement import attributes, bounds, pins_at, text_width
from .power_research import matched
from .preservation import outside
from .revision import snapshot
from .sheet import design_check, ensure
from .terminals import check_clearance, edges, mark_cells, occupied, saved_guard
from .tracks import Board, label_box, rectangle, segment
from .workspace import clone, fingerprint


def suitable(item,nf,footprint):
    pf = str(nf*1000)
    prefix = "CL21A"+pf[:2]+str(len(pf)-2)
    code = item.get("code") or ""
    mpn = item.get("mpn") or ""
    desc = item.get("description") or ""
    return (re.fullmatch(r"C[1-9]\d{0,10}",code) and item.get("footprint")==footprint
            and item.get("package")=="C0805" and str(item.get("brand")).startswith("SAMSUNG(")
            and re.fullmatch(prefix+r"K[A-Z0-9]{6}",mpn) and item.get("name") in (mpn,mpn+"_"+code)
            and f"容值:{nf/1000:g}uF;" in desc and "精度:±10%;" in desc and "温度系数:X5R;" in desc
            and re.search(r"额定电压:(10|16|25|50)V;",desc) is not None)


def lookup(nf,job,*,expected=None):
    old = job["parts"]["cout"]
    shape = job["page"]["shapes"][old["code"]]
    pf = str(nf*1000)
    project = Project()
    version = project.initialize()
    with project.opened():
        rows = search(project,expected["mpn"] if expected else "CL21A"+pf[:2]+str(len(pf)-2))
        candidates = sorted((r for r in rows if suitable(r,nf,old["binding"]["footprint"])),
                            key=lambda r:int(r["code"][1:]))
        if expected:
            candidates = [r for r in candidates if all(r.get(k)==expected[k]
                          for k in ("code","mpn","device","name","footprint","symbol"))]
        for index in range(0,min(24,len(candidates)),6):
            group = candidates[index:index+6]
            details = project.query([x["code"] for x in group])
            for item,row in zip(group,details,strict=True):
                if not matched(row,item) or dict(row["pins"])!={"1":"1","2":"2"}:
                    continue
                report = dict(schema="copperpact.library.v1",bridge=version,rows=[row],
                              retrieved=datetime.now(timezone.utc).isoformat())
                report["sha256"] = digest(report)
                binding = dict(old["binding"],name=item["name"],device=item["device"])
                lib = dict(schema="copperpact.bindings.v1",parts={item["code"]:binding})
                if symbol_shapes([report],lib)[item["code"]]==shape:
                    return dict(item,nf=nf),report
    raise ValueError("未找到同脚距、同封装的已核对电容")


def capacity(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([unµμ])F",text)
    ensure(match,"无法核对原生电容显示值")
    return Decimal(match[1])*(1 if match[2]=="n" else 1000)


def body_cells(part,shape):
    # A library bodyBBox may use screen Y while native PART.BBOX uses local
    # Y up. Mirror the body before placement, never the measured pin tips.
    l,b,r,t = shape["body"]
    reflected = dict(body=[l,-t,r,-b])
    return rectangle(*bounds(part,shape)) | rectangle(*bounds(part,reflected))


def slot(job,obs,guard,part,shape,display,*,boxes=None):
    """Search the same frame, keeping existing manual labels and conductors fixed."""
    page = job["page"]
    frame = page["frames"][part["group"]]
    ink,symbols,ports = occupied(job,obs,guard)
    fixed = ink|symbols|ports|mark_cells(obs,guard["labels"],page["rails"])
    if boxes is not None:
        fixed.update(filter_clearance.cells(boxes))
    for placed in job["parts"].values():
        fixed.update(body_cells(placed,page["shapes"][placed["code"]]))
    for w in obs["wires"]:
        for edge in edges(w["line"]):
            fixed.update(segment(*edge))
    # A grid of clearance around each existing feature, including label ink.
    blocked = {(x+u,y+v) for x,y in fixed for u in (-5,0,5) for v in (-5,0,5)}
    left,bottom,right,top = Board(frame).box
    cx,cy = part["at"]
    places = sorted((abs(x-cx)+abs(y-cy),abs(x-cx),x,y)
                    for x in range(left+45,right-35,5) for y in range(bottom+25,top-25,5))
    for _,_,x,y in places:
        if (x,y) in blocked:
            continue
        p = dict(part,at=[x,y],binding=dict(part["binding"],name=display))
        pins = list(pins_at(p,shape))
        ensure([pin[2] for pin in pins]==["left","right"],"需要横向双端电容符号")
        board = Board(frame)
        board.reserve(p,shape,pins,anchors=attributes(p,shape))
        body = body_cells(p,shape)
        local = board.ink|board.symbols|board.ports|body
        if blocked & local or body & board.ink or not all(map(board.inside,body)):
            continue
        routes = []
        for (u,v,_),net,side in zip(pins,p["pins"],(-1,1)):
            end = u+side*(text_width(net)+10)
            path = segment((u,v),(end,v))
            label = [min(u,end)+5,v,0]
            mark = label_box(*label[:2],text_width(net),0)
            cells = set(path[1:])|mark
            if cells & (blocked|local) or not all(map(board.inside,cells)):
                break
            routes.append(dict(line=[u,v,end,v],net=net,label=label))
            local.update(cells)
        if len(routes)==2:
            return [x,y],routes
    raise ValueError("原功能区没有足够的安全空位，未移动其他器件")


def draft(saved,study,reference,plan,item,report):
    root = saved["folder"]
    old,obs,receipt,sha = snapshot(root)
    ensure(sha==plan["project"]==saved["sha256"] and digest(old)==saved["job_sha256"],
           "工程已变化，需重新复算")
    guard = saved_guard(root,obs)
    original = old["parts"]["cout"]
    values = [item["nf"]]*2
    boxes = None
    if plan.get("balanced"):
        values = plan["candidates"][plan["chosen"]]["values"]
        boxes = filter_clearance.bodies(root,obs)
    retain = values[0]==plan["before_nf"]
    ref = original["ref"]
    ident = receipt["ids"][ref]
    check_writable(guard,{ident})
    ensure(ref not in saved["power_view"].get("protected_refs",[]) and
           original["pins"]==["VHI","GND"] and original["code"]==study["selected"]["cout"]["code"]
           and capacity(guard["display_names"].get(ident,""))==plan["before_nf"],"输出支路或手工保护不符")
    ensure(plan.get("proposed_count")==len(values)==2 and item["nf"]==plan["unit_nf"]==values[-1]
           and plan["proposed_nf"]==sum(values) and (retain or values[0]==values[-1])
           and (item["code"]!=original["code"] or values[-1]==plan["before_nf"]),"并联档位不一致")
    row, = report["rows"]
    ensure(suitable(item,item["nf"],original["binding"]["footprint"]) and matched(row,item)
           and dict(row["pins"])=={"1":"1","2":"2"},"电容库身份、封装或引脚变化")
    binding = dict(original["binding"],device=item["device"],name=item["name"])
    code = item["code"]
    lib = dict(schema="copperpact.bindings.v1",parts={code:binding},source=report["sha256"])
    shape = symbol_shapes([report],lib)[code]
    shapes = old["page"]["shapes"]
    ensure(shape==shapes[original["code"]]==shapes.get(code,shape),"电容几何不匹配")
    job = deepcopy(old)
    target = job["parts"]["cout"]
    if not retain:
        target.update(code=code,binding=binding)
    job["page"]["shapes"][code] = shape
    refs = {p["ref"] for p in job["parts"].values()}
    extra = next(f"C{i}" for i in range(1,len(refs)+2) if f"C{i}" not in refs)
    ensure("parallel" not in job["parts"] and extra not in receipt["ids"],"重复并联支路")
    added = dict(target,ref=extra,code=code,binding=binding)
    added["at"],routes = slot(old,obs,guard,added,shape,f"{item['nf']/1000:g}uF",boxes=boxes)
    job["parts"]["parallel"] = added
    pins = deepcopy(reference["pins"])
    ensure(pins[ref]==[original["code"],"VHI","GND"],"原图独立预期不符")
    for name in ([extra] if retain else [ref,extra]):
        pins[name] = [code,"VHI","GND"]
        job["oracle"][name] = dict(code=code,pins=["VHI","GND"])
    # Preserve baseline calculations as historical inputs only, never as the new simulation.
    first = study["selected"]["cout"] if retain else item
    new = dict(study,selected=dict(study["selected"],cout=first,parallel=item),
               baseline_calculation=study["calculation"],
               calculation=dict(cout_nf=sum(values),count=2,unit_nf=item["nf"]),
               filter_revision=dict(plan=plan,original=digest(study),library=report["sha256"],
                                    refs=[ref,extra],unit_nf=item["nf"]))
    expect = dict(source="升压滤波改版 · "+digest(new),pins=pins)
    job.update(library=digest([old["library"],lib]),design=digest([old["design"],digest(new)]),
               expected=digest(dict(schema="copperpact.expected.v1",project_id=old["project_id"],**expect)))
    ensure(not design_check(job),"并联电容逐脚预期不符")
    kept = outside(page_state(root,obs["page"]),set() if retain else {ident})
    change = dict(kind="filter",base=sha,input_sha256=digest(old),target_sha256=digest(job),
                  observed=digest(obs),native=digest(guard),retained_sha256=digest(kept),
                  refs=[ref,extra],before=original["code"],after=code,routes=routes)
    if boxes is not None:
        change.update(retain=retain,boxes=digest(boxes),values=values)
    return job,new,expect,change,kept,obs,receipt


def additions(obs,original,routes):
    prior = {w["id"]:w for w in original}
    now = {w["id"]:w for w in obs["wires"]}
    ensure(len(now)==len(prior)+2==len(obs["wires"]) and all(now.get(k)==v for k,v in prior.items()),
           "原有导线或新增导线数量变化")
    new = now.keys()-prior.keys()
    def geometry(w):
        return w["net"],edges(w["line"])
    ensure(sorted(geometry(now[k]) for k in new)==sorted(map(geometry,routes)),
           "新导线与预览不符")
    return new


def apply(root,job,change,kept,obs,receipt):
    from .visual import perform, steps
    project = clone(root,change["base"])
    version = project.check_host()
    ensure(fingerprint(root)==change["base"],"副本创建期间原图已变化")
    for key,data in (("drawing",job),("proposal",change),("routes",change["routes"])):
        store(project.folder,key+".json",data)
    shape = job["page"]["shapes"][change["after"]]
    target,extra = [dict(p,anchors=attributes(p,shape))
                    for p in (job["parts"]["cout"],job["parts"]["parallel"])]
    actions = [] if change.get("retain") else [
        ("替换升压电容 "+target["ref"],"replace",dict(part=target,before=change["before"]))]
    actions.extend(steps(job,[extra],change["routes"],initial=False))
    project,result = perform(project,job,actions,receipt)
    ids = result["ids"]
    refs = change["refs"][1:] if change.get("retain") else change["refs"]
    ensure(result==dict(receipt,ids={**receipt["ids"],**{r:ids[r] for r in refs}}),
           "非目标器件身份发生变化")
    store(project.folder,"receipt.json",result)
    return reopen(project,job,result,version,retained=kept,authorized={ids[r] for r in refs},
                  added_wires=(obs["wires"],change["routes"]),sources=[(root,change["base"])])


def read_filter(root,job,study):
    current,obs,receipt,sha = snapshot(root)
    ensure(current==job,"副本与批准的图纸不一致")
    guard = saved_guard(root,obs)
    check_clearance(job,obs,guard)
    if study["filter_revision"]["plan"].get("balanced"):
        boxes = filter_clearance.bodies(root,obs)
        extra = job["parts"]["parallel"]
        part, = [p for p in obs["parts"] if p["ref"]==extra["ref"]]
        routes = []
        for pin in part["points"]:
            matches = [w for w in obs["wires"] if pin in (w["line"][:2],w["line"][-2:])]
            ensure(len(matches)==1 and len(matches[0]["line"])==4 and matches[0]["id"] in guard["labels"],
                   "新增引线分支或网标变化")
            wire = matches[0]
            label = guard["labels"][wire["id"]]
            routes.append(dict(wire,label=[*label["at"],label["rotation"]]))
        filter_clearance.verify(boxes,extra,routes)
    branches = []
    for role in ("cout","parallel"):
        wanted = study["selected"][role]
        ref = job["parts"][role]["ref"]
        part, = [p for p in obs["parts"] if p["ref"]==ref]
        raw = guard["display_names"].get(receipt["ids"][ref],"")
        ensure(part["pins"]==["VHI","GND"] and part["code"]==wanted["code"]
               and part["package"]==wanted["package"] and capacity(raw)==wanted["nf"],
               "重开电容、封装或网络不符 "+ref)
        branches.append(dict(ref=ref,nf=int(capacity(raw)),code=part["code"],pins=part["pins"]))
    return branches,sha
