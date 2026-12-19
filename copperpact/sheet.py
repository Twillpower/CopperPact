"""Compile typed, data-only inputs to single-sheet instructions and compare evidence."""

from collections import Counter
from math import isfinite
import re

from .contract import digest, fields, string
from .planning import plan
from .layout import check_density, compose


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


def prepare(data, expected, library, *, shapes=None):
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
    fields(expected, {"schema", "project_id", "source", "pins"} |
           ({"dividers"} if type(expected) is dict and "dividers" in expected else set()))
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
        ensure(type(roles) is list and roles, "不支持该引脚表")
        check_density(ref, len(roles))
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
    extra = {}
    if "dividers" in expected:
        from .dividers import validate
        specs = expected["dividers"]
        extra = dict(dividers=specs, divider_checks=validate(specs, parts))
    page = compose(parts, style, modules, shapes=shapes)
    if shapes:
        base = data["name"].split("·")[0].strip()
        if match(r"[\w -]{1,12}",base) and match(r"[\w-]{1,15}",data["project_id"]):
            page["titles"] = dict(sheet="SCH_"+base, board="BD_"+data["project_id"])
    return dict(page=page, schema="copperpact.drawing.v2", project_id=data["project_id"], name=data["name"],
                design=digest(data), expected=digest(expected), library=digest(library),
                parts=parts, oracle=oracle, **extra)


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


def _connected(graph, start):
    reached, pending = set(), [start]
    while pending:
        point = pending.pop()
        if point not in reached:
            reached.add(point)
            pending.extend(graph[point])
    return reached


def _point(value):
    ensure(type(value) is list and len(value) == 2
           and all(type(n) is int or (type(n) is float and isfinite(n)) for n in value),
           "引线坐标无效")
    return tuple(value)


class _UnsplitContact(ValueError):
    """An explicit endpoint falls in the interior of an unsplit segment."""


def leads(readback, rails=None, *, components=None):
    """Check the native graph and identify only independently movable pin leads."""
    graph, names, pins = {}, {}, {}
    ensure(type(readback.get("wires")) is list, "缺少引线回读")
    for wire in readback["wires"]:
        ensure(type(wire) is dict and type(wire.get("line")) is list, "缺少引线坐标")
        line, ident = wire["line"], wire.get("id")
        string(ident)
        ensure(ident not in names, "重复导线")
        ensure(type(wire.get("net")) is str, "缺少引线网络回读")
        names[ident] = wire["net"]
        # Each native primitive contains independent segment pairs, possibly
        # reversed or unordered. It must be connected without borrowing edges.
        local = {}
        ensure(line and len(line) % 4 == 0, "引线缺少完整线段")
        for i in range(0, len(line), 4):
            a, b = _point(line[i:i+2]), _point(line[i+2:i+4])
            ensure((a[0] == b[0]) != (a[1] == b[1]), "引线坐标无效")
            ensure(b not in graph.get(a, {}), "引线重复或折返")
            graph.setdefault(a, {})[b] = ident
            graph.setdefault(b, {})[a] = ident
            local.setdefault(a, set()).add(b)
            local.setdefault(b, set()).add(a)
        ensure(_connected(local, a) == local.keys(), "不连续引线 " + ident)

    for part in readback["parts"]:
        ensure(type(part.get("points")) is list and len(part["points"]) == len(part["pins"]),
               "缺物理引脚坐标")
        for n, (point, net) in enumerate(zip(part["points"], part["pins"]), 1):
            p = _point(point)
            pin = f"{part['ref']}.{n}"
            ensure(p not in pins, "多个引脚占用同一引线端点")
            ensure((p in graph) == (net is not None), "端点连接异常 " + pin)
            if net is not None:
                string(net)
            pins[p] = (pin, net, part["ref"])

    # Junctions require explicit vertices on every path. A plain crossing
    # between two segment interiors is not a vertex and cannot join nets.
    for axis in (0, 1):
        tracks = {}
        for p in graph.keys() | pins.keys():
            tracks.setdefault(p[axis], []).append(p)
        for track in tracks.values():
            track.sort()
            for i, p in enumerate(track):
                for q, ident in graph.get(p, {}).items():
                    if p[axis] == q[axis] and p < q and track[i+1] != q:
                        contact = track[i+1]
                        ensure(ident not in graph.get(contact, {}).values(), "引线折返重叠")
                        raise _UnsplitContact(f"引线 {ident} 未在接点处分段或重叠 {contact}")

    owners, visited = {}, set()
    for start in graph:
        if start in visited:
            continue
        nodes = _connected(graph, start)
        visited.update(nodes)
        ids = {ident for p in nodes for ident in graph[p].values()}
        attached = nodes & pins.keys()
        ensure(attached, "存在多余导线")
        if components is not None:
            for point in attached:
                components[point] = start
        ensure(sum(len(graph[p]) for p in nodes) == 2*(len(nodes)-1), "引线存在多余回路")
        ends = {p for p in nodes if len(graph[p]) == 1}
        # A single independent stub may terminate in a label or a power flag.
        # Every leaf of a shared tree must terminate in an actual pin.
        stub = len(attached) == 1 and len(ends) == 2 and attached <= ends
        ensure(stub or ends <= attached, "引线分支悬空")
        pin, net, ref = pins[min(attached)]
        ensure(all(pins[p][1] == net for p in attached), "异网引脚短接 " + pin)
        nets = {names[ident] for ident in ids}
        ensure(nets <= {net, ""}, "引线网络异常 " + pin)
        if "" in nets:
            flag = stub and (rails is None or net in rails)
            branch = len(ends) > 2 and net in nets
            ensure(flag or branch, "引线网名缺失 " + pin)
        owners.update(dict.fromkeys(ids, ref if stub and len(ids) == 1 else None))
    return owners


def observation_key(job):
    """Bind a readback to the exact drawing inputs, including captured positions."""
    return dict(project_id=job["project_id"], input_sha256=digest(job))


def sheet_content(readback):
    """Only compare physical edits after validating each original observation."""
    return {k:v for k,v in readback.items() if k not in ("project_id", "input_sha256")}


def verify(job, readback):
    """Report each comparison independently. No execution or release authority."""
    parts = {p["ref"]: p for p in job["parts"].values()}
    observed, issues = {}, []
    ensure(type(readback) is dict and type(readback.get("pages")) is int and readback["pages"] == 1 and
           type(readback.get("parts")) is list and type(readback.get("drc")) is list
           and readback.get("reopened") is True, "缺重开、完整图页或原生规则证据")
    binding = observation_key(job)
    identity = "unbound"
    if binding.keys() & readback.keys():
        for field, expected in binding.items():
            if readback.get(field) != expected:
                issues.append(dict(field=field, expected=expected, actual=readback.get(field)))
        identity = "mismatch" if issues else "matched"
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
    components = {}
    try:
        leads(readback, job.get("page", {}).get("rails", {}), components=components)
    except _UnsplitContact as exc:
        # Report inter-object contact alongside frame and independent pin errors.
        issues.append(dict(field="unsplit_contact", detail=str(exc)))
    if "page" in job:
        frames = job["page"]["frames"]
        if job["page"].get("style") in ("functional.v2", "functional.v3"):
            titles = job["page"].get("titles")
            if titles and readback.get("titles") != titles:
                issues.append(dict(field="titles",expected=titles,actual=readback.get("titles")))
            # Endpoint names alone cannot distinguish a continuous circuit
            # from several disconnected stubs carrying identical labels.
            from .placement import pins_at
            local = {}
            for ref, part in parts.items():
                shape = job["page"]["shapes"][part["code"]]
                if "mirror" in part and observed.get(ref, {}).get("mirror") is not part["mirror"]:
                    issues.append(dict(ref=ref, field="mirror"))
                points = [pin[:2] for pin in pins_at(part, shape)]
                if observed.get(ref, {}).get("points") != points:
                    issues.append(dict(ref=ref, field="pin_geometry"))
                for point, net in zip(points,part["pins"]):
                    if net and net not in job["page"]["rails"]:
                        local.setdefault((part["group"],net),set()).add(components.get(tuple(point)))
            for (group, net), paths in local.items():
                if len(paths)!=1 or None in paths:
                    issues.append(dict(field="split_local_net", group=group, net=net))
            for i,(net,refs) in enumerate(job["page"]["index"]):
                if any([x,130-16*i,value] not in readback.get("notes", [])
                       for x,value in ((40,net),(165,refs))):
                    issues.append(dict(field="signal_index",net=net))
        # Reopened lines are segment pairs. Every segment must stay inside
        # the same functional frame, including branches with a shared owner.
        for wire in readback["wires"]:
            line = wire["line"]
            if not any(all(x < a < x+w and y-h < b < y-25
                           for a,b in zip(line[::2],line[1::2]))
                       for x,y,w,h in (f["box"] for f in frames)):
                issues.append(dict(field="wire_outside_frame", wire=wire["id"]))
        panels = job["page"].get("panels", [])
        for panel in panels:
            if any([x,y,value] not in readback.get("notes", [])
                   for x,y,value,_ in panel["texts"]):
                issues.append(dict(field="panel_text", box=panel["box"]))
        if (sorted(readback.get("frames", [])) != sorted(f["box"] for f in frames+panels)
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
                observation_identity=identity, observed_sha256=digest(readback), **binding)
