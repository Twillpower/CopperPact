"""Intersect catalog rows, PDF tables and tested transient models before drawing."""
from datetime import datetime, timezone
import re

from . import vendor_index, rail_spice
from .contract import digest
from .converter_research import ceramic
from .library import Project, search, complete
from .module_dialog import screen
from .power_research import passive, connectors, matched
from .sheet import ensure


def ports(s):
    return [dict(code=connectors()[0]["code"],ports=[net,"GND"])
            for net in ["VIN","VA","VB"]+(["EN"] if "enable" in s["modules"] else [])]


def candidates(project, s, folder, families=None):
    best, ranking = {}, []
    for family in ("TLV733P","TLV757P"):
        rows = search(project,family[:-1])
        bundle = vendor_index.discover(family,folder)
        for row in rows:
            order = row.get("mpn") or ""
            match = re.fullmatch(family[:-1]+r"(\d\d)PDBVR", order)
            if not match or not str(row.get("brand")).startswith("TI(") or row.get("name")!=order:
                continue
            mv = int(match[1])*100
            k = "a" if mv==s["out_mv"] else "b" if mv==s["aux_mv"] else None
            if not k:
                continue
            trace = dict(order=order,code=row.get("code"),rail=k)
            ranking.append(trace)
            try:
                info,raw = vendor_index.regulator(bundle,family,order,mv,folder)
                desc = row.get("description") or ""
                ma = info["max_ma"]
                unit = str(ma)+"mA" if ma<1000 else f"{ma/1000:g}A"
                ensure(str(row.get("package")).startswith("SOT-23-5") and
                       all(x in desc for x in ("输出类型:固定;",f"输出电压:{mv/1000:g}V;",f"输出电流:{unit};"))
                       and re.fullmatch(r"C[1-9]\d{0,10}",row.get("code") or ""),"商城参数与资料不符")
                ensure(info["vin_mv"][0]<=s["in_mv"]<=s["max_mv"]<=info["vin_mv"][1] and
                       mv+info["drop_mv"]<=s["in_mv"] and
                       (s["load_ma"]+(3 if "led" in s["modules"] else 0) if k=="a" else s["aux_ma"])<=ma,
                       "输入、电流或压差不足")
                score = (info["drop_mv"],ma,order,row["code"])
                trace.update(drop_mv=score[0],max_ma=ma)
                if families is not None:
                    pair = families.setdefault(family,{})
                    if k not in pair or score<pair[k][0]:
                        pair[k] = score,trace,info,raw
                if k not in best or score<best[k][0]:
                    best[k] = score,row,info,raw
            except ValueError as ex:
                trace["reason"] = str(ex)
    ensure(set(best)=={"a","b"},"缺少两路可核验的在产稳压器与未加密模型")
    return best,ranking


def select(project,s,folder,families=None):
    best,ranking = candidates(project,s,folder,families)
    items,manual,libs = {},{},{}
    for k in ("a","b"):
        _,items[k],manual[k],libs[k] = best[k]
    items["bypass"] = ceramic(project,2200)
    items["pull"] = passive(project,"0603WAF1002T5E","R0603","UNI-ROYAL")
    ensure("阻值:10kΩ;" in items["pull"]["description"] and "精度:±1%;" in items["pull"]["description"],
           "上拉电阻参数不符")
    if "uv" in s["modules"]:
        m,raw = vendor_index.supervisor(vendor_index.discover("TLV803E",folder),folder)
        valid = [r for r in search(project,m["family"]) if r.get("mpn")==r.get("name")==m["order"]
                 and str(r.get("brand")).startswith("TI(") and str(r.get("package")).startswith("SOT-23-3")
                 and f"复位超时:{m['delay_ms']}ms;" in r.get("description","")]
        ensure(len(valid)==1 and m["threshold_mv"]*1.035<s["in_mv"] and
               m["threshold_mv"]*.98>=s["out_mv"]+manual["a"]["drop_mv"] and
               s["max_mv"]/9900<.5 and min(manual[k]["lo"] for k in ("a","b"))>=.3,
               "复位器阈值、低电平或灌电流不符")
        items["uv"],manual["uv"],libs["uv"] = valid[0],m,raw
        items["filter"] = passive(project,"CL21B104KBCNNNC","C0805","SAMSUNG")
        ensure("容值:100nF;" in items["filter"]["description"],"监控旁路不符")
    if "led" in s["modules"]:
        valid = [r for r in search(project,"KT0603R") if r.get("mpn")==r.get("name")=="KT-0603R"
                 and r.get("brand")=="KENTO" and all(x in r.get("description","") for x in
                 ("发光颜色:红色;","正向压降(Vf):1.8V~2.4V;","正向电流:20mA;"))]
        ensure(len(valid)==1,"红色指示灯规格冲突")
        items["led"] = valid[0]
        ohms = s["ohms"]
        items["limit"] = passive(project,f"0603WAF{ohms}0T5E","R0603","UNI-ROYAL")
        desc = items["limit"]["description"]
        ensure(f"阻值:{ohms}Ω;" in desc and "精度:±1%;" in desc and "功率:100mW;" in desc,"限流阻值不符")
    return items,manual,libs,ranking


def compare(simulator,s,data,libs,families,runs):
    """Characterize complete alternative pairs under the same load and modules."""
    chosen = [data[k]["order"] for k in ("a","b")]
    for pair in families.values():
        if set(pair)!={"a","b"}:
            continue
        orders = [pair[k][2]["order"] for k in ("a","b")]
        trial = dict(orders=orders,selected=orders==chosen)
        pair["a"][1]["trial"] = trial
        models = dict(data,**{k:pair[k][2] for k in pair})
        trial["models"] = [models[k]["model"]["runtime"] for k in ("a","b")]
        try:
            cases = runs if trial["selected"] else rail_spice.run(
                simulator,s,models,dict(libs,**{k:pair[k][3] for k in pair}))
            trial["peak_ma"] = round(max(-1000*r["values"]["peak"] for r in cases),3)
            trial["decks"] = [r["sha256"] for r in cases]
        except ValueError as exc:
            trial["reason"] = "备选仿真未通过 · "+str(exc)[:100]


def research(s,simulator,folder):
    screen(s)
    project = Project()
    version = project.initialize()
    with project.opened():
        families = {}
        items,data,libs,ranking = select(project,s,folder,families)
        codes = list(dict.fromkeys([p["code"] for p in items.values()]+[ports(s)[0]["code"]]))
        rows = project.query(codes)
    ensure([r.get("code") for r in rows]==codes and all(map(complete,rows)), "缺少封装或符号")
    by_code = {r["code"]:r for r in rows}
    for k,item in items.items():
        row = by_code[item["code"]]
        expected = data[k]["pins"] if k in data else (
            {"1":"A","2":"K"} if k=="led" else {"1":"1","2":"2"})
        ensure(matched(row,item) and dict(row["pins"])==expected, "封装或实物脚序冲突 "+k)
    report = dict(schema="copperpact.library.v1",bridge=version,rows=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    runs = rail_spice.run(simulator,s,data,libs)
    compare(simulator,s,data,libs,families,runs)
    return items,data,runs,ranking,dict(report,sha256=digest(report))
