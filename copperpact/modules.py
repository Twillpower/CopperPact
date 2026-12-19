"""Pure, single-domain capability search and physical connection planning."""

from collections import Counter, defaultdict, deque
from datetime import date

from .catalog import BYPASS, MODULES, OBSERVED, OBSERVED_SHA256, PARTS, PORTS
from .contract import digest, fields, string


def differences(expected, actual):
    """Compare multisets, preserving duplicate endpoint errors."""
    result = {}
    for net in sorted(expected.keys() | actual.keys()):
        a, b = Counter(expected.get(net, [])), Counter(actual.get(net, []))
        if a != b:
            result[net] = dict(missing=sorted((a-b).elements()), extra=sorted((b-a).elements()))
    return result


def route(source, target):
    queue = deque([(source, [])])
    seen = {source}
    while queue:
        port, path = queue.popleft()
        for key, module in MODULES.items():
            nxt = module["right"]
            if module["left"] == port and nxt not in seen:
                if nxt == target:
                    return [*path, key]
                seen.add(nxt)
                queue.append((nxt, [*path, key]))
    return []


def positive(number):
    if type(number) is not int or not 0 < number <= 10**12:
        raise ValueError("参数需要正整数且不超过 10^12")


def validate(spec):
    optional = {"quotes", "choices", "prefer"}
    fields(spec, {"source", "target", "supply", "mv", "logic_mv", "available_ma", "allocations_ma",
                  "rate_bps", "isolated", "direction", "duplex", "termination", "resources"}
           | (optional & spec.keys()))
    for key in ("source", "target", "supply", "direction", "duplex", "termination"):
        string(spec[key], 40)
    for key in ("mv", "logic_mv", "available_ma", "rate_bps"):
        positive(spec[key])
    if type(spec["isolated"]) is not bool or spec.get("prefer", "rate_fit") not in ("rate_fit", "cost"):
        raise ValueError("隔离需布尔值，偏好可选 rate_fit 或 cost")
    for key in ("allocations_ma", "resources", "choices", "quotes"):
        mapping = spec.get(key, {})
        if type(mapping) is not dict or len(mapping) > 64:
            raise ValueError("需要有限的资源、分配或报价映射")
        for name, value in mapping.items():
            string(name, 80)
            if key == "allocations_ma":
                positive(value)
            elif key == "quotes":
                fields(value, ("unit_fen", "currency", "quantity", "date", "source"))
                positive(value["unit_fen"])
                positive(value["quantity"])
                string(value["source"])
                string(value["date"], 10)
                if value["currency"] != "CNY" or date.fromisoformat(value["date"]).isoformat() != value["date"]:
                    raise ValueError("只接收人民币分和 ISO 日期")
            else:
                string(value, 80)


def evidence(code, roles):
    part = PARTS.get(code)
    row = next((r for r in OBSERVED["rows"] if r["code"] == code), None)
    if not part or not row or digest(OBSERVED) != OBSERVED_SHA256:
        return None
    pins = [[str(i), name] for i, name in enumerate(roles, 1)]
    if (row["name"] != part["mpn"] or not part.get("source") or not part.get("package")
            or not all(row.get(k) for k in ("symbol", "device", "footprint"))
            or row["pins"] != pins or sorted(row["pads"]) != sorted(p[0] for p in pins)):
        return None
    return dict(part, code=code, library={k: row[k] for k in ("device", "symbol", "footprint")})


def quote_for(spec, code, qty):
    quote = spec.get("quotes", {}).get(code)
    return quote if quote and quote["quantity"] == qty else None


def costing(spec, counts):
    lines, missing, subtotal = [], [], 0
    for code, qty in sorted(counts.items()):
        quote = quote_for(spec, code, qty)
        lines.append(dict(code=code, quantity=qty, quote=quote))
        if quote:
            subtotal += qty * quote["unit_fen"]
        else:
            missing.append(code)
    return dict(currency="CNY", scope="module_parts", lines=lines, missing=missing,
                known_fen=None if len(missing) == len(lines) else subtotal,
                total_fen=None if missing else subtotal)


def candidates(spec, key):
    module = MODULES[key]
    rows = []
    for code in module["candidates"]:
        fact = evidence(code, [item[0] for item in module["pins"]])
        failures = []
        if not fact:
            failures.append("evidence")
        else:
            if not fact["mv"][0] <= spec["mv"] <= fact["mv"][1]:
                failures.append("supply_range")
            if not fact.get("min_bps", 1) <= spec["rate_bps"] <= fact["max_bps"]:
                failures.append("rate")
        if spec.get("choices", {}).get(key, code) != code:
            failures.append("not_chosen")
        rows.append(dict(code=code, evidence=fact, excluded=failures, quote=quote_for(spec, code, 1)))
    return rows


def choose(rows, prefer):
    eligible = [r for r in rows if not r["excluded"]]
    if not eligible:
        return None, "no_candidate"
    if prefer == "cost" and len(eligible) > 1:
        if not all(r["quote"] for r in eligible):
            return None, "incomparable_prices"
        return min(eligible, key=lambda r: r["quote"]["unit_fen"]), "cost"
    return min(eligible, key=lambda r: r["evidence"]["max_bps"]), "rate_fit"


def circuit(spec, parts, capacitor):
    nets, directions = defaultdict(list), defaultdict(list)
    devices, nc, endpoints = {}, [], set()

    def connect(endpoint, net, direction):
        if endpoint in endpoints:
            raise ValueError("重复端点 " + endpoint)
        endpoints.add(endpoint)
        if net is None:
            nc.append(endpoint)
        else:
            nets[net].append(endpoint)
            directions[net].append(direction)

    def device(key, owner, fact, pins, near=None):
        mapping = {}
        for i, (role, net, mode) in enumerate(pins, 1):
            connect(f"{key}.{i}", net, mode)
            mapping[str(i)] = dict(role=role, net=net, direction=mode)
        devices[key] = dict(module=owner, part=fact, pins=mapping, near=near, domain="local")

    supply = spec["supply"]
    connect("usb.vbus" if supply == "usb" else supply + ".vcc", "power", "out")
    connect(supply + ".gnd", "ground", "out")
    for side, port in (("in", spec["source"]), ("out", spec["target"])):
        for role, mode in PORTS[port].items():
            if side == "out":
                mode = {"in": "out", "out": "in", "io": "io"}[mode]
            connect(side + "." + role, port + "." + role, mode)
    for key, fact in parts.items():
        module = MODULES[key]
        device(key, key, fact, module["pins"])
        decoupling = {"bypass": "power"}
        if "auxiliary" in module:
            decoupling["aux"] = key + "." + module["auxiliary"]
        for suffix, net in decoupling.items():
            pin = next(i for i, item in enumerate(module["pins"], 1) if item[1] == net)
            device(key + "." + suffix, key, capacitor,
                   [("1", net, "passive"), ("2", "ground", "passive")], f"{key}.{pin}")

    for net, modes in directions.items():
        if len(modes) < 2 or not (set(modes) == {"io"} or (
                modes.count("out") == 1 and set(modes) <= {"out", "in", "sink", "passive"})):
            raise ValueError("悬空或端口方向冲突 " + net)
    return dict(schema="copperpact.circuit.v1", devices=devices, nets=dict(nets), nc=nc,
                resources=spec["resources"], ports=dict(upstream=spec["source"], downstream=spec["target"]))


def solve(spec):
    validate(spec)
    path = route(spec["source"], spec["target"])
    gaps, checks, parts = [], [], {}
    report = dict(status="unsupported", modules=path, gaps=gaps, rules=checks,
                  candidates={}, selected={}, reasons={}, circuit=None, cost=None, rail=None,
                  catalog=digest([MODULES, PORTS, PARTS, OBSERVED_SHA256]), release_allowed=False)

    def rule(name, valid, failure="unknown"):
        checks.append(dict(id=name, outcome="pass" if valid else failure))
        if not valid:
            gaps.append(name)

    rule("conversion", bool(path))
    if spec["isolated"]:
        rule("data_isolation", False)
        rule("isolated_power", False)
    if not path:
        return report
    first, last = MODULES[path[0]], MODULES[path[-1]]
    rule("single_domain", spec["logic_mv"] == spec["mv"])
    rule("supply", spec["supply"] == first.get("supply", "external"))
    rule("direction", spec["direction"] == first.get("direction", "hardware"))
    for key in ("termination", "duplex"):
        rule(key, spec[key] == last.get(key, "none"))
    required = set(PORTS[spec["source"]]) if spec["source"] == "uart" else set()
    rule("resources", set(spec["resources"]) == required)
    used = [v.strip().casefold() for v in spec["resources"].values()]
    rule("exclusive_pins", len(set(used)) == len(used), "violation")
    rule("choices", set(spec.get("choices", {})) <= set(path))
    rule("allocations", set(spec["allocations_ma"]) == set(path))
    if "allocations" not in gaps:
        allocated = sum(spec["allocations_ma"].values())
        margin = spec["available_ma"] - allocated
        report["rail"] = dict(source=spec["supply"], mv=spec["mv"], allocated_ma=allocated,
                              margin_ma=margin, basis="user_allocation")
        rule("current_budget", margin >= 0, "violation")
    capacitor = evidence(BYPASS, ["1", "2"])
    rule("bypass_evidence", bool(capacitor and capacitor["nf"] == 100
                                and capacitor["mv"][1] >= spec["mv"]))
    for key in path:
        rows = candidates(spec, key)
        report["candidates"][key] = rows
        chosen, reason = choose(rows, spec.get("prefer", "rate_fit"))
        report["reasons"][key] = reason
        rule(key + "." + reason, chosen is not None)
        if chosen:
            parts[key] = chosen["evidence"]
            report["selected"][key] = chosen["code"]
    if any(check["outcome"] == "violation" for check in checks):
        report["status"] = "rejected"
    if gaps:
        return report
    ir = circuit(spec, parts, capacitor)
    report["cost"] = costing(spec, Counter(d["part"]["code"] for d in ir["devices"].values()))
    checks.append(dict(id="component_prices", outcome="unknown" if report["cost"]["missing"] else "pass"))
    checks.append(dict(id="address_conflicts", outcome="not_applicable", reason="无寻址器件"))
    report.update(status="review_required", circuit=ir,
                  dependencies=[dict(producer=a, consumer=b, port=MODULES[a]["right"])
                                for a, b in zip(path, path[1:])])
    return report
