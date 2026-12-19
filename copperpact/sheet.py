"""Compile typed, data-only inputs to single-sheet instructions and compare evidence."""

from collections import Counter
from math import isfinite
import re

from .contract import digest, fields, string
from .planning import plan
from .layout import compose


def ensure(ok, why):
    if not ok:
        raise ValueError(why)


def match(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value)


def position(at):
    ensure(isinstance(at, list) and len(at) == 2 and
           all(type(i) is int and 0 < i <= 10000 for i in at), "坐标须为正整数，单位 10 mil")


def layout(data):
    fields(data, ("schema", "planning", "placement", "boundary"))
    ensure(all(type(data[k]) is dict for k in ("planning", "placement", "boundary")), "布局记录无效")
    result = plan(data["planning"])
    ir = result["circuit"]
    ensure(ir and result["status"] == "review_required", "上游缺少可复算的电路草案")
    fields(data["placement"], ir["devices"])
    parts, physical = {}, {}
    for key, dev in ir["devices"].items():
        loc = data["placement"][key]
        ensure(type(loc) is list and len(loc) == 3, "缺少放置位置")
        parts[key] = [*loc, dev["part"]["code"]]
        for number in dev["pins"]:
            endpoint = key + "." + number
            physical[endpoint] = endpoint
    used = set()
    for key, row in data["boundary"].items():
        ensure(key not in parts and type(row) is list and len(row) == 5 and
               type(row[4]) is list, "边界连接器无效")
        parts[key] = row[:4]
        for number, port in enumerate(row[4], 1):
            string(port, 80)
            ensure(port not in physical, "边界端口重复")
            physical[port] = f"{key}.{number}"
            used.add(port)
    endpoints = {p for group in ir["nets"].values() for p in group}
    ensure(endpoints | set(ir["nc"]) == physical.keys() and used <= endpoints, "边界端口须逐一绑定")
    nets = {k: [physical[p] for p in group] for k, group in ir["nets"].items()}
    return {k:d["module"] for k,d in ir["devices"].items()}, dict(schema="copperpact.sheet.v1", name=result["name"], project_id=result["project_id"],
                source=result["revision"], parts=parts, nets=nets, nc=ir["nc"])


def prepare(data, expected, library):
    data = dict(data)
    style = data.pop("layout", {})
    modules = {}
    if data.get("schema") == "copperpact.layout.v2":
        ensure(type(data.get("placement")) is dict and type(data.get("boundary")) is dict,
               "缺布局或边界")
        data["placement"] = {k:[v,1,1] for k,v in data["placement"].items()}
        ensure(all(type(v) is list and len(v)==3 for v in data["boundary"].values()), "边界格式异常")
        data["boundary"] = {k:[v[0],1,1,*v[1:]] for k,v in data["boundary"].items()}
        data["schema"] = "copperpact.layout.v1"
    if data.get("schema") == "copperpact.layout.v1":
        modules, data = layout(data)
    if data.get("schema") == "copperpact.sheet.v2":
        ensure(type(data.get("parts")) is dict and all(type(v) is list and len(v)==2
               for v in data["parts"].values()), "需要位号和商城号")
        data["parts"] = {k:[v[0],1,1,v[1]] for k,v in data["parts"].items()}
        data["schema"] = "copperpact.sheet.v1"
    fields(data, ("schema", "name", "project_id", "source", "parts", "nets", "nc"))
    fields(expected, ("schema", "project_id", "source", "pins"))
    fields(library, ("schema", "source", "parts"))
    ensure(data["schema"] == "copperpact.sheet.v1" and expected["schema"] == "copperpact.expected.v1"
           and library["schema"] == "copperpact.bindings.v1", "未知图纸或证据版本")
    ensure(data["project_id"] == expected["project_id"], "预期所属项目不匹配")
    string(data["project_id"], 80)
    string(data["name"], 50)
    for record in (data, expected, library):
        string(record["source"])
    ensure(all(type(obj) is dict for obj in (data["parts"], data["nets"], expected["pins"],
                                             library["parts"])) and type(data["nc"]) is list,
           "图纸映射无效")
    ensure(0 < len(data["parts"]) <= 64, "单页支持 1 至 64 个单部件器件")
    pins, names = {}, set()
    for net, group in [*data["nets"].items(), (None, data["nc"])]:
        ensure(type(group) is list, "端点需要数组")
        if net is not None:
            ensure(match(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,39}", net) and len(group) >= 2,
                   "网络名无效或缺少对端")
            net = net.upper()
            ensure(net not in names, "网络名大小写冲突")
            names.add(net)
        for endpoint in group:
            string(endpoint, 100)
            ensure(endpoint not in pins, "重复端点 " + endpoint)
            pins[endpoint] = net
    parts, refs = {}, set()
    for key, row in data["parts"].items():
        ensure(match(r"[\w.-]{1,60}", key) and type(row) is list and len(row) == 4, "器件格式错误")
        ref, x, y, code = row
        position([x, y])
        ensure(match(r"[A-Z]{1,8}[1-9][0-9]{0,5}", ref) and ref not in refs, "位号无效或重复")
        refs.add(ref)
        ensure(match(r"C[1-9][0-9]{0,11}", code) and code in library["parts"], "缺器件库证据")
        binding = library["parts"][code]
        fields(binding, ("name", "device", "footprint", "roles"))
        string(binding["name"])
        ensure(all(match("[a-f0-9]{32}", binding[k]) for k in ("device", "footprint")), "库身份无效")
        roles = binding["roles"]
        ensure(type(roles) is list and 0 < len(roles) <= 128, "不支持该引脚表")
        nets = []
        for n, role in enumerate(roles, 1):
            string(role, 80)
            pin = f"{key}.{n}"
            ensure(pin in pins, "缺连接或明确 NC " + pin)
            nets.append(pins.pop(pin))
        parts[key] = dict(ref=ref, at=[x, y], code=code, pins=nets, binding=binding)
    ensure(not pins, "未知端点 " + str(sorted(pins)[:3]))
    fields(expected["pins"], refs)
    oracle = {}
    for ref, row in expected["pins"].items():
        ensure(type(row) is list and len(row) >= 2 and match(r"C[1-9][0-9]*", row[0]), "预期缺编号")
        ensure(all(v is None or match(r"[\w.+-]+", v) for v in row[1:]), "预期网络无效")
        oracle[ref] = dict(code=row[0], pins=[v.upper() if v else None for v in row[1:]])
    page = compose(parts, style, modules)
    return dict(page=page, schema="copperpact.drawing.v2", project_id=data["project_id"], name=data["name"],
                design=digest(data), expected=digest(expected), library=digest(library),
                parts=parts, oracle=oracle)


def endpoint_errors(expected, actual):
    errors = []
    for ref in sorted(expected.keys() | actual.keys()):
        a, b = expected.get(ref), actual.get(ref)
        if not a or not b or a["code"] != b["code"]:
            errors.append(dict(ref=ref, expected=a and a["code"], actual=b and b["code"]))
            if not a or not b:
                continue
        for i in range(max(len(a["pins"]), len(b["pins"]))):
            old = a["pins"][i] if i < len(a["pins"]) else "<missing>"
            new = b["pins"][i] if i < len(b["pins"]) else "<missing>"
            if old != new:
                errors.append(dict(ref=ref, pin=i+1, expected=old, actual=new))
    return errors


def design_check(job):
    return endpoint_errors(job["oracle"], {p["ref"]: p for p in job["parts"].values()})


def leads(readback, rails=None):
    """Map leads to their owners. Supply the design rails to verify unnamed flag wires."""
    wires, assigned, tips, claimed = {}, {}, {}, set()
    for w in readback.get("wires", []):
        ensure(type(w) is dict and type(w.get("line")) is list and
               len(w["line"]) in (4,8,12), "缺失或不支持的引线")
        string(w.get("id"))
        ensure(w["id"] not in wires, "重复导线")
        ensure(type(w.get("net")) is str, "缺少引线网络回读")
        line = w["line"]
        links = {}
        for i in range(0,len(line),4):
            x,y,u,v = line[i:i+4]
            ensure(all(type(n) is int or (type(n) is float and isfinite(n)) for n in (x,y,u,v))
                   and ((x==u) != (y==v)),
                   "引线坐标无效")
            links.setdefault((x,y), []).append((u,v))
            links.setdefault((u,v), []).append((x,y))
        # Native segment pairs can arrive reversed or out of order. Follow the
        # path from a tip so an isolated loop cannot hide behind two valid tips.
        ends = {p for p, adjacent in links.items() if len(adjacent) == 1}
        ensure(len(ends) == 2, "不连续引线")
        prev, point = None, next(iter(ends))
        while point in links:
            adjacent = links.pop(point)
            if prev is not None:
                adjacent.remove(prev)
            if not adjacent:
                break
            ensure(len(adjacent) == 1, "引线存在分支")
            nxt = adjacent[0]
            if prev is not None:
                ensure((point[0]-prev[0])*(nxt[0]-point[0]) +
                       (point[1]-prev[1])*(nxt[1]-point[1]) >= 0, "引线折返重叠")
            prev, point = point, nxt
        ensure(not links and point in ends, "不连续引线")
        tips[w["id"]] = ends
        wires[w["id"]] = w
    for part in readback["parts"]:
        ensure(type(part.get("points")) is list and len(part["points"]) == len(part["pins"]),
               "缺物理引脚坐标")
        for n, (point, net) in enumerate(zip(part["points"], part["pins"]), 1):
            matches = [w for w in wires.values() if tuple(point) in tips[w["id"]]]
            ensure(len(matches) == int(net is not None), f"端点引线不唯一 {part['ref']}.{n}")
            if net is not None:
                wire = matches[0]
                ident = wire["id"]
                string(net)
                # A power flag can supply the net name at the far end of a
                # single lead. Shared wires must name both pins' common net.
                if wire["net"] == "":
                    ensure(ident not in assigned and (rails is None or net in rails),
                           f"引线网名缺失 {part['ref']}.{n}")
                else:
                    ensure(wire["net"] == net, f"引线网络异常 {part['ref']}.{n}")
                ensure(tuple(point) not in claimed, "多个引脚占用同一引线端点")
                claimed.add(tuple(point))
                assigned[ident] = None if ident in assigned else part["ref"]
    ensure(wires.keys() == assigned.keys(), "存在多余导线")
    return assigned


def verify(job, readback):
    """Report each comparison independently. No execution or release authority."""
    parts = {p["ref"]: p for p in job["parts"].values()}
    observed, issues = {}, []
    ensure(type(readback) is dict and readback.get("pages") == 1 and
           type(readback.get("parts")) is list and type(readback.get("drc")) is list
           and readback.get("reopened") is True, "缺重开、完整图页或原生规则证据")
    for row in readback["parts"]:
        ensure(type(row) is dict and type(row.get("pins")) is list, "缺引脚回读")
        ref = row.get("ref")
        string(ref, 30)
        ensure(ref not in observed and row.get("code"), "重复位号或缺少料号")
        observed[ref] = row
        part = parts.get(ref)
        if not part:
            continue
        for key, wanted in (("at", part["at"]), ("roles", part["binding"]["roles"]),
                            ("nc", [i is None for i in part["pins"]]),
                            ("footprint", part["binding"]["footprint"]),
                            ("pads", [str(i+1) for i in range(len(part["pins"]))])):
            if row.get(key) != wanted:
                issues.append(dict(ref=ref, field=key, expected=wanted, actual=row.get(key)))
    leads(readback, job.get("page", {}).get("rails", {}))
    if "page" in job:
        frames = job["page"]["frames"]
        # Reopened lines are segment pairs. Every segment must stay inside
        # the same functional frame, including branches with a shared owner.
        for wire in readback["wires"]:
            line = wire["line"]
            if not any(all(x < a < x+w and y-h < b < y-25
                           for a,b in zip(line[::2],line[1::2]))
                       for x,y,w,h in (f["box"] for f in frames)):
                issues.append(dict(field="wire_outside_frame", wire=wire["id"]))
        if (sorted(readback.get("frames", [])) != sorted(f["box"] for f in frames)
                or any([f["box"][0]+12,f["box"][1]-17,f["title"]] not in readback.get("notes", [])
                       for f in frames)):
            issues.append(dict(field="module_frames"))
        for ref in parts.keys() & observed.keys():
            if observed[ref].get("rotation") != parts[ref]["rotation"]:
                issues.append(dict(ref=ref,field="rotation"))
    for attr in ("uid", "primitive", "local_footprint"):
        counts = Counter(p.get(attr) for p in observed.values())
        if any(not ident or (attr != "local_footprint" and n != 1) for ident, n in counts.items()):
            issues.append(dict(field=attr))
    checks = dict(design_reference=design_check(job), drawing=endpoint_errors(parts, observed),
                  readback_reference=endpoint_errors(job["oracle"], observed),
                  binding=issues, drc=readback["drc"])
    return dict(checks=checks, consistent=not any(checks.values()), release_allowed=False,
                project_id=job["project_id"], input_sha256=digest(job), observed_sha256=digest(readback))
