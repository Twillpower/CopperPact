"""Compose by port role. Reserve control slots so changes never move an existing part."""
from .contract import digest
from .datasheets import check_connectors
from .library import symbol_shapes
from .module_research import ports
from .placement import bounds, pins_at, validate, text_width
from .sheet import ensure, prepare, design_check


def components(s):
    # Logical keys are stable across module combinations and independent of references.
    yield "input","J1","port",["VIN","GND"]
    yield "pull","R1","pull",["VIN","EN"]
    for i,rail in enumerate(("a","b")):
        out = "V"+rail.upper()
        yield rail,"U"+str(i+1),rail,dict(IN="VIN",GND="GND",EN="EN",NC=None,OUT=out)
        yield rail+"in","C"+str(1+2*i),"bypass",["VIN","GND"]
        yield rail+"out","C"+str(2+2*i),"bypass",[out,"GND"]
        yield rail+"port","J"+str(i+2),"port",[out,"GND"]
    if "enable" in s["modules"]:
        yield "enable","J4","port",["EN","GND"]
    if "uv" in s["modules"]:
        yield "uv","U3","uv",{"GND":"GND","RESET#":"EN","VDD":"VIN"}
        yield "filter","C5","filter",["VIN","GND"]
    if "led" in s["modules"]:
        yield "limit","R2","limit",["VA","LAMP"]
        yield "led","D1","led",dict(A="LAMP",K="GND")


def layout(job,shapes,s):
    frames = []
    # Independent bays are allocated by function. Empty slots remain available
    # for subsequent revisions. All footprints must fit their measured envelope.
    rows = [("输入与共用使能",["input","pull","enable","uv","filter"]),
            (f"A 路   {s['out_mv']} mV",["ain","a","aout","aport"]),
            (f"B 路   {s['aux_mv']} mV",["bin","b","bout","bport"])]
    width,height,gap = 1100,175,10
    for group,(title,slots) in enumerate(rows):
        top = 755-group*(height+gap)
        if group==1:
            slots.extend(["limit","led"])
        pitch = (width//len(slots))//10*10
        frames.append(dict(title=title,box=[35,top,width,height]))
        for i,key in enumerate(slots):
            part = job["parts"].get(key)
            if not part:
                continue
            shape = shapes[part["code"]]
            validate(shape,len(part["pins"]))
            angle = 180 if key=="led" else 90 if key=="input" else 270 if key.endswith("port") or key=="enable" else 0
            x = 35+width//2 + (2*i+1-len(slots))*pitch//2
            part.update(at=[x,top-height//10*5-15],rotation=angle,group=group)
            if key=="led":
                # Emission arrows extend below the body in the native rendering.
                part["label_side"] = "above"
            l,b,r,t = bounds(part,shape)
            ensure(l>x-pitch/2 and r<x+pitch/2 and t-b<=70 and
                   text_width(part["binding"]["name"])<=pitch-30, "模块符号或标注超出预留空间")
            for a,y,side in pins_at(part,shape):
                ensure(side in ("left","right") and abs(a-x)+40<pitch/2+1
                       and top-height+30<y<top-45,"符号引脚超出模块槽位")
    job["page"] = dict(style="functional.v2",modular=True,frames=frames,shapes=shapes,
                       rails=dict(GND="AnalogGround",VIN="Power",VA="Power",VB="Power",EN="Power"),
                       titles=dict(sheet="SCH_"+job["name"],board="BD_"+job["project_id"]),index=[])


def routes(job,pins,keys=None):
    # A switched supply and the control rail use labelled stubs. A series
    # branch within a module must be physically continuous.
    result,local = [],{}
    for key,p in job["parts"].items():
        if keys is not None and key not in keys:
            continue
        points = pins[p["ref"]]
        ensure(len(points)==len(p["pins"]),"引脚数量不符")
        for net,(x,y,side) in zip(p["pins"],points):
            if net is None:
                continue
            if net not in job["page"]["rails"]:
                local.setdefault(net,[]).append((x,y,side))
                continue
            left = side=="left"
            end = x+(-35 if left else 25)
            result.append(dict(net=net,line=[x,y,end,y],label=[end,y,180 if left else 0]))
    for net,pair in local.items():
        ensure(len(pair)==2,"局部网端点不完整")
        (x,y,a),(u,v,b) = sorted(pair)
        ensure(a=="right" and b=="left" and y==v and x<u,"串联支路无法直连")
        result.append(dict(net=net,line=[x,y,u,v]))
    return result


def build(project,s,proposal,provider,items,data,runs,ranking,report):
    check_connectors([report],ports(s))
    ensure(digest({k:v for k,v in report.items() if k!="sha256"})==report["sha256"],"查库快照变化")
    bindings = {}
    for row in report["rows"]:
        pins = dict(row["pins"])
        bindings[row["code"]] = dict(name=row["name"],device=row["device"],footprint=row["footprint"],
                                     roles=[pins[str(i+1)] for i in range(len(pins))])
    library = dict(schema="copperpact.bindings.v1",source=report["sha256"],parts=bindings)
    shapes = symbol_shapes([report],library)
    parts,nets,nc,expected = {},{},[],{}
    for key,ref,role,links in components(s):
        code = ports(s)[0]["code"] if role=="port" else items[role]["code"]
        parts[key] = [ref,code]
        names = bindings[code]["roles"]
        values = [links[n] for n in names] if isinstance(links,dict) else links
        for i,n in enumerate(values,1):
            (nc if n is None else nets.setdefault(n,[])).append(f"{key}.{i}")
        # Independent physical numbering from the DBV, DBZ and LED pin tables.
        physical = {"a":["VIN","GND","EN",None,"VA"],"b":["VIN","GND","EN",None,"VB"],
                    "uv":["GND","EN","VIN"],"led":["LAMP","GND"]}
        expected[ref] = [code,*physical.get(role,values)]
    study = dict(spec=s,provider=provider,proposal_sha256=digest(proposal),library=report["sha256"],
                 manual=data,selected=items,ranking=ranking,calculation=dict(runs=runs))
    ref = dict(source="TI DBV / DBZ · "+digest(study),pins=expected)
    oracle = dict(schema="copperpact.expected.v1",project_id=project,**ref)
    design = dict(schema="copperpact.sheet.v2",project_id=project,source=digest(study),
                  name="独立稳压",parts=parts,nets=nets,nc=nc,
                  layout=dict(sections=[["稳压",[list(parts)[i:i+5] for i in range(0,len(parts),5)]]]))
    job = prepare(design,oracle,library)
    layout(job,shapes,s)
    ensure(not design_check(job),"物理引脚与功能端口不符")
    return job,study,ref
