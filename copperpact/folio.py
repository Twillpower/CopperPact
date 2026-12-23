"""Data-only validation of multi-page schematics by physical reference and pin."""

from collections import Counter, defaultdict
from copy import deepcopy
import re

from .contract import digest, fields, string


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _token(value, pattern, subject):
    _require(type(value) is str and re.fullmatch(pattern, value), subject + "无效")


def _list(values, subject):
    _require(type(values) is list and values, subject + "需要非空列表")
    return values


def _mapping(values, subject):
    _require(type(values) is dict and all(type(k) is str for k in values), subject + "需要名称映射")
    return values


def _pin(number):
    # Pin numbers are identifiers. A1, EP and leading zeroes cannot be cast to int.
    _token(number, r"[A-Za-z0-9_][A-Za-z0-9_+-]{0,39}", "脚号或焊盘编号")
    return number


def _role(value):
    if value is None or value == "":
        return None
    string(value)
    return value


def _symbol(row):
    code = row["code"]
    string(row.get("name"))
    for field in ("device", "symbol", "footprint"):
        _token(row.get(field), r"[a-f0-9]{32}", code + " 的 " + field)
    geo = row.get("geometry")
    _require(type(geo) is dict and geo.get("uuid") == row["symbol"]
             and row.get("supplier", code) == code, "器件库身份冲突 " + code)
    names, geometry = {}, {}
    for pair in _list(row.get("pins"), "器件引脚"):
        _require(type(pair) is list and len(pair) == 2, "缺引脚编号与名称 " + code)
        number = _pin(pair[0])
        _require(number not in names, "器件脚号重复 " + code + "." + number)
        names[number] = _role(pair[1])
    for point in _list(geo.get("pins"), "符号引脚"):
        _require(type(point) is dict, "符号缺引脚 " + code)
        number = _pin(point.get("pinNumber"))
        _require(number not in geometry, "符号脚号重复 " + code + "." + number)
        geometry[number] = _role(point.get("pinName"))
    pads = [_pin(n) for n in _list(row.get("pads"), "封装焊盘")]
    _require(geometry == names, "符号脚号或名称不匹配 " + code)
    _require(len(pads) == len(names) and set(pads) == names.keys(), "引脚和焊盘未一一对应 " + code)
    if "unitGeometries" in row:
        sections = _mapping(row["unitGeometries"], "分部几何")
        _require(len(sections) > 1, "缺少符号分部 " + code)
        actual = {}
        for name, section in sections.items():
            string(name)
            _require(type(section) is dict and section.get("uuid") == row["symbol"], "分部身份不符 " + name)
            for point in _list(section.get("pins"), "分部引脚"):
                _require(type(point) is dict, "缺少分部引脚 " + name)
                number = _pin(point.get("pinNumber"))
                _require(number not in actual, "分部共用脚号 " + code + "." + number)
                actual[number] = point
        _require(actual == {p["pinNumber"]:p for p in geo["pins"]}, "分部引脚与完整符号不符 " + code)


def _library(reports, required):
    selected = {}
    try:
        reports = iter(reports)
    except TypeError as exc:
        raise ValueError("查库报告需要列表") from exc
    for report in reports:
        fields(report, ("schema", "bridge", "retrieved", "rows", "sha256"))
        _require(report["schema"] == "copperpact.library.v1" and
                 report["sha256"] == digest({k:v for k,v in report.items() if k != "sha256"}),
                 "查库报告版本或摘要不符")
        string(report["bridge"])
        string(report["retrieved"])
        seen = set()
        for row in _list(report["rows"], "查库结果"):
            code = row.get("code") if type(row) is dict else None
            _token(code, r"C[1-9][0-9]{0,11}", "商城编号")
            _require(code not in seen, "报告内编号重复 " + code)
            seen.add(code)
            if code in required:
                _symbol(row)
                _require(code not in selected or selected[code] == row, "多份查库报告冲突 " + code)
                selected[code] = row
    _require(selected.keys() == required, "缺库证据 " + ", ".join(sorted(required - selected.keys())))
    return selected


def _units(parts):
    """Expand logical units, keeping a single owner for every physical pad."""
    units = {}
    for ref, part in parts.items():
        numbers = part["pins"].keys()
        if "units" not in part:
            units[ref] = (ref, numbers)
            continue
        covered = set()
        for suffix, pins in _mapping(part["units"], "分部").items():
            _token(suffix, r"[A-Za-z0-9_-]+", "分部编号")
            unit = ref + "." + suffix
            for number in _list(pins, unit):
                _require(_pin(number) in numbers and number not in covered, "分部脚号重复或未知 " + unit)
                covered.add(number)
            units[unit] = (ref, pins)
        _require(covered == numbers, "器件分部未覆盖全部脚号 " + ref)
    return units


def _pages(pages, units):
    owners, names = {}, set()
    for number, page in enumerate(_list(pages, "图页"), 1):
        _mapping(page, "图页")
        fields(page, {"name", "groups"} | ({"notes"} & page.keys()))
        string(page["name"])
        name = page["name"].strip().casefold()
        _require(name not in names, "图页名称重复 " + page["name"])
        names.add(name)
        notes = page.get("notes", [])
        _require(type(notes) is list, "图页说明需要列表")
        for text in notes:
            string(text)
        for group in _list(page["groups"], "功能组"):
            fields(group, ("title", "units"))
            string(group["title"])
            for unit in _list(group["units"], "组内单元"):
                string(unit)
                _require(unit in units and unit not in owners, "重复或未知单元 " + unit)
                owners[unit] = number
    _require(owners.keys() == units.keys(), "有单元未分配图页")
    return owners


def unit_geometry(job, unit):
    """Match native subparts by their exact pin sets, never by ordinal or caption."""
    string(unit)
    ref, _, suffix = unit.partition(".")
    part = job["parts"].get(ref)
    _require(part is not None, "未知器件 " + ref)
    row = job["library"][part["code"]]
    if "units" not in part:
        _require(not suffix and unit == ref and "unitGeometries" not in row, "缺少分部声明 " + unit)
        return None, row["geometry"]
    _require(suffix in part["units"], "未知分部 " + unit)
    numbers = set(part["units"][suffix])
    candidates = [(name, geo) for name,geo in row.get("unitGeometries", {}).items()
                  if {p["pinNumber"] for p in geo["pins"]} == numbers]
    _require(len(candidates) == 1, "无法按原生分部脚号定位符号 " + unit)
    return candidates[0]


def _links(parts, units, owners):
    locations = defaultdict(set)
    for unit, (ref, numbers) in units.items():
        if unit not in owners or ref not in parts:
            continue
        pins = parts[ref]["pins"]
        for number in numbers:
            net = pins.get(number)
            if type(net) is str:
                locations[net].add(owners[unit])
    return {net:sorted(pages) for net,pages in locations.items() if len(pages) > 1}


def _physical(parts):
    counts, codes, spellings = Counter(), set(), {}
    _require(_mapping(parts, "器件"), "缺少物理器件")
    for ref, part in parts.items():
        _token(ref, r"[A-Z]{1,8}[1-9][0-9]{0,5}", "位号")
        _mapping(part, "器件")
        fields(part, {"code", "pins"} | ({"units"} & part.keys()))
        _token(part["code"], r"C[1-9][0-9]{0,11}", "商城编号")
        codes.add(part["code"])
        _require(_mapping(part["pins"], "物理引脚"), "缺少物理引脚 " + ref)
        for number, net in part["pins"].items():
            _pin(number)
            if net is None:
                continue
            _token(net, r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,39}", "网络名")
            _require(spellings.setdefault(net.upper(),net) == net, "网络名大小写冲突 " + net)
            counts[net] += 1
    for net, count in counts.items():
        _require(count >= 2, "网络缺少对端 " + net)
    return codes


def compose(project_id, name, sections):
    """Combine explicit physical parts and pages without consulting an oracle."""
    _token(project_id, r"[\w-]{1,80}", "项目标识")
    string(name)
    parts, pages = {}, []
    for section in _list(sections, "设计分段"):
        fields(section, ("pages", "parts"))
        new = _mapping(section["parts"], "器件")
        repeated = parts.keys() & new.keys()
        _require(not repeated, "重复位号 " + ", ".join(sorted(repeated)))
        parts.update(new)
        pages.extend(_list(section["pages"], "图页"))
    _physical(parts)
    units = _units(parts)
    links = _links(parts, units, _pages(pages, units))
    return deepcopy(dict(schema="copperpact.folio.v1", project_id=project_id, name=name,
                         parts=parts, pages=pages, links=sorted(links)))


def _logical(design, expected):
    fields(design, ("schema","project_id","name","pages","parts","links"))
    fields(expected, ("schema","source","project_id","parts","links"))
    _require(design["schema"] == "copperpact.folio.v1" and
             expected["schema"] == "copperpact.folio.expected.v1", "未知多页工程或预期版本")
    _token(design["project_id"], r"[\w-]{1,80}", "项目标识")
    _require(design["project_id"] == expected["project_id"], "独立预期所属项目不一致")
    string(design["name"])
    string(expected["source"])
    parts = design["parts"]
    codes = _physical(parts)
    fields(expected["parts"], parts)
    for ref, part in parts.items():
        oracle = expected["parts"][ref]
        fields(oracle, ("code","pins"))
        _require(oracle["code"] == part["code"], "独立料号不一致 " + ref)
        numbers = part["pins"].keys()
        fields(oracle["pins"], numbers)
        for number, net in part["pins"].items():
            wanted = oracle["pins"][number]
            if wanted != net:
                raise ValueError(f"独立预期接线不一致 {ref}.{number}，预期 {wanted!r}，实接 {net!r}")
    units = _units(parts)
    owners = _pages(design["pages"], units)
    links = _links(parts, units, owners)
    declared = design["links"]
    _require(type(declared) is list and all(type(n) is str for n in declared)
             and len(declared) == len(links) and set(declared) == links.keys(), "跨页网络清单不符")
    fields(expected["links"], links)
    for net, pages in links.items():
        assertion = expected["links"][net]
        _require(type(assertion) is list and all(type(i) is int for i in assertion)
                 and sorted(assertion) == pages, "独立预期跨页范围不符 " + net)
    return codes, units, links


def preflight(design, expected):
    """No symbol, board or editor claim is implied by a logical match."""
    codes, units, links = _logical(design, expected)
    parts = design["parts"]
    pins = [net for part in parts.values() for net in part["pins"].values()]
    return dict(mode="offline", status="review_required", scope="logical",
                project_id=design["project_id"], input_sha256=digest(design),
                expected_sha256=digest(expected), pages=len(design["pages"]),
                parts=len(parts), units=len(units), pins=len(pins), nc=pins.count(None),
                nets=len(set(pins) - {None}), links=links, required_codes=sorted(codes),
                release_allowed=False)


def prepare(design, expected, reports):
    """Require the original library and geometry proof before any native operation."""
    codes, units, _ = _logical(design, expected)
    parts = design["parts"]
    library = _library(reports, codes)
    for ref, part in parts.items():
        _require(part["pins"].keys() == set(library[part["code"]]["pads"]),
                 "缺少或多出物理引脚 " + ref)
    job = deepcopy(dict(design, library=library, expected=digest(expected)))
    for unit, (ref, _) in units.items():
        if "unitGeometries" in library[parts[ref]["code"]]:
            unit_geometry(job, unit)
    return job


def verify(job, observed):
    """Check actual unit membership, NC flags and the global physical netlist."""
    _mapping(observed, "回读")
    _require(type(observed.get("pages")) is list and type(observed.get("drc")) is list,
             "缺少回读页清单或原生规则结果")
    actual = _mapping(observed.get("parts"), "回读物理器件")
    checks = {k:[] for k in ("identity","pages","units","parts","pins","links")}
    checks["drc"] = observed["drc"]
    stamp = digest(job)

    def compare(category, key, wanted, got):
        if wanted != got:
            checks[category].append(dict(field=key, expected=wanted, actual=got))

    compare("identity","project_id",job["project_id"],observed.get("project_id"))
    compare("identity","input_sha256",stamp,observed.get("input_sha256"))
    parts = job["parts"]
    units = _units(parts)
    planned = _pages(job["pages"], units)
    owners, ids = {}, set()
    compare("pages","count",len(job["pages"]),len(observed["pages"]))
    for number, page in enumerate(observed["pages"], 1):
        _mapping(page, "回读图页")
        uid = page.get("id")
        string(uid)
        if uid in ids:
            checks["pages"].append(dict(page=number, duplicate_id=uid))
        ids.add(uid)
        if number <= len(job["pages"]):
            compare("pages",number,job["pages"][number-1]["name"],page.get("name"))
        seen = set()
        for unit, item in _mapping(page.get("units"), "回读单元").items():
            _mapping(item,"单元回读")
            ident = item.get("id")
            string(ident)
            if ident in seen:
                checks["units"].append(dict(page=number, unit=unit, duplicate_id=ident))
            if unit in owners:
                checks["units"].append(dict(page=number, duplicate_unit=unit, first_page=owners[unit]))
            seen.add(ident)
            owners[unit] = number
            if unit in units:
                ref, numbers = units[unit]
                flags = _mapping(item.get("pins"), "回读空接标记")
                compare("pins",unit,sorted(numbers),sorted(flags))
                for pin in numbers:
                    wanted = parts[ref]["pins"][pin] is None
                    if flags.get(pin) is not wanted:
                        checks["pins"].append(dict(unit=unit, pin=pin, expected_nc=wanted, actual=flags.get(pin)))
    compare("units","pages",planned,owners)
    compare("parts","references",sorted(parts),sorted(actual))
    for ref in sorted(parts.keys() & actual.keys()):
        _mapping(actual[ref], "回读器件")
        compare("parts",ref,parts[ref]["code"],actual[ref].get("code"))
        pins = _mapping(actual[ref].get("pins"), "回读脚号")
        compare("pins",ref,sorted(parts[ref]["pins"]),sorted(pins))
        for pin, net in parts[ref]["pins"].items():
            compare("pins",ref+"."+pin,net,pins.get(pin))
    compare("links","pages",_links(parts,units,planned),_links(actual,units,owners))
    return dict(project_id=job["project_id"], input_sha256=stamp, observed_sha256=digest(observed),
                consistent=not any(checks.values()), checks=checks, release_allowed=False)
