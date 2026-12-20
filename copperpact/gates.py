"""Search an EDA system library and compile a two-input combinational module."""

from datetime import datetime, timezone
import json
import re

from .autodesign import normalize
from .catalog import BYPASS, OBSERVED
from .contract import digest
from .datasheets import CONNECTORS, check_connectors
from .interfaces import inspect
from .library import Project, complete, symbol_shapes
from .logic_manual import FAMILY, ORDER, consult
from .modules import evidence
from .planning import rate
from .sheet import prepare, design_check, ensure

# Functional requirements, independent of the vendor, MPN and physical pinout.
FUNCTIONS = {
    "异或门": ("0110", r"异或|\bXOR\b|(?:不同|不一致)时?[，, ]?输出(?:为)?高"),
    "与非门": ("1110", r"与非|\bNAND\b|(?:都|均|同时)为?高(?:电平)?时?[，, ]?输出才?为?低"),
    "或非门": ("1000", r"或非|\bNOR\b|(?:都|均|同时)为?低(?:电平)?时?[，, ]?输出才?为?高"),
    "或门": ("0111", r"(?<!异)或门|\bOR\s+gate\b|任一(?:路|输入)?为?高(?:电平)?时?[，, ]?输出为?高"),
    "与门": ("0001", r"与门|\bAND\s+gate\b|(?:都|均|同时)为?高(?:电平)?时?[，, ]?输出才?为?高"),
}
SEARCH = """
const rows=await eda.lib_Device.search(__CLI__.args.key,undefined,undefined,undefined,100,__CLI__.args.page);
return rows.map(d=>({name:d.name,brand:d.manufacturer,code:d.supplierId,mpn:d.manufacturerId,
  package:d.footprintName,description:d.description,device:d.uuid,footprint:d.footprintUuid,symbol:d.symbolUuid}));
"""


def functions(text):
    # A bit string without the input convention is not a truth table.
    tables = re.findall(r"00[、，, ]+01[、，, ]+10[、，, ]+11\s*时?[，, ]*(?:输出|Y)"
                        r"(?:依次)?[为是:：= ]*([01]{4})(?!\d)", text, re.I)
    names = [name for name, (bits, pattern) in FUNCTIONS.items()
             if bits in tables or re.search(pattern, text, re.I)]
    ensure(not tables or (len(names) == 1 and set(tables) == {FUNCTIONS[names[0]][0]}),
           "真值表与支持的逻辑门不匹配，请确认输入顺序和输出。")
    return names


def intent(data):
    text = "，".join(data["turns"])
    found = functions(text)
    if not found:
        return None
    specified = set(re.findall(r"SN74LVC1G[A-Z0-9]+", text.upper()))
    ensure(len(specified) <= 1 and all(ORDER.fullmatch(m) for m in specified),
           "请给出唯一的完整 DBVR 订货号，或只说明逻辑功能。")
    ensure(len(found) == 1 and not re.search(
        r"不要|禁止|不能|反相|开漏|施密特|三输入|3\s*输入|多路|隔离|LED|指示灯|"
        r"电平转换|上拉|下拉|滤波|延时|锁存|电池|升压|降压|USB|UART|RS.?485|改版|原工程|"
        r"(?:不一致|不同)时?输出低|[非不无].{0,3}(?:高阻|轻载|空载)|负载电流|低阻|重载|"
        r"(?<![与或])非门|同或|异或非|不同电平|(?<![A-Z])(?:Nexperia|onsemi|Diodes)\b|"
        r"(?:SOT(?![- ]?23[- ]?5(?![A-Z0-9]))|TSSOP|SOIC|DFN|QFN)",
        text, re.I), "仅支持一组明确的双输入组合逻辑及同电平、轻载接口，请核对附加要求。")
    _, quantities, readings = normalize(data)
    # Do not silently drop a second, unscoped voltage/current or a negative sign.
    for turn in data["turns"]:
        for reading in readings:
            turn = turn.replace(reading["quote"], "")
        ensure(not re.search(r"\d\s*m?[VAW](?![a-z])", turn, re.I), "请用供电电压、可用电流标明数值与单位。")
    facts = inspect(data["turns"])[0]
    rates = {rate(re.sub(r"\s+", "", f["quote"].lower())) for f in facts if f["kind"] == "rate"}
    ensure(len(rates) < 2 and None not in rates, "请给出唯一的输入速率。")
    questions = []
    if "mv" not in quantities or not re.search(r"同(?:一)?电平|输入.{0,6}(?:高电平|电压|电平|[0-9]\s*m?V)", text, re.I):
        questions.append("供电和输入高电平是多少 V？需要二者同电平。")
    if "available_ma" not in quantities:
        questions.append("请说明本模块的可用电流，单位 mA。")
    if not rates:
        questions.append("每路数字信号的最高速率是多少 bps？")
    if not re.search("高阻|轻载|空载", text):
        questions.append("输出是否仅接高阻输入？")
    model = data["proposal"]
    if model:
        questions.extend(model["questions"])
    if questions:
        return dict(questions=list(dict.fromkeys(questions)))
    if model:
        cited = "，".join(f["quote"] for f in model["facts"])
        ensure(found[0] in functions(cited), "模型未引用逻辑功能，请说明门类型和输出条件。")
    ensure(0 < next(iter(rates)) <= 1_000_000, "当前只评估低速组合逻辑，最高输入速率限制为 1 Mbps。")
    if specified:
        quantities["required_mpn"] = specified.pop()
    return dict(function=found[0], truth=FUNCTIONS[found[0]][0], rate_bps=rates.pop(),
                readings=readings, request_sha256=digest(data), **quantities)


def page_search(project, key, page):
    ensure(re.fullmatch(FAMILY + r"\d{0,3}", key), "搜索词越界")
    project.guard()
    result = project.call("invoke", "--session", project.sid, "--timeout", "120000",
                          "--code", SEARCH, "--args", json.dumps(dict(key=key, page=page)))
    ensure(type(result) is list and len(result) <= 100, "器件搜索返回异常")
    return result


def candidates(project, function, queries, required=None):
    """Expand exact searches only from product families encountered in the public index."""
    stems, seen = set(), set()
    if required:
        match = ORDER.fullmatch(required)
        ensure(match, "订货号不受支持")
        stems.add(match[1])

    def searches():
        if not required:
            for page in range(1, 7):
                yield FAMILY, page
        for key in sorted(stems)[:4]:
            yield key, 1

    for key, page in searches():
        rows = page_search(project, key, page)
        queries.append(dict(key=key, page=page, count=len(rows)))
        for item in rows:
            name = item.get("name") or ""
            if not (str(item.get("brand")).startswith("TI(") and
                    "逻辑类型:" + function + ";" in (item.get("description") or "")):
                continue
            family = re.match(FAMILY + r"\d{2,3}(?=[A-Z])", name)
            if family and key == FAMILY:
                stems.add(family[0])
            if (ORDER.fullmatch(name) and name not in seen and (not required or required == name)
                    and item.get("mpn") == name and
                    re.fullmatch(r"C[1-9]\d{0,9}", item.get("code") or "") and
                    (item.get("package") or "").startswith("SOT-23-5_")):
                seen.add(name)
                yield item


def discover(project, spec):
    queries, rejected = [], []
    for item in candidates(project, spec["function"], queries, spec.get("required_mpn")):
        try:
            manual = consult(item["mpn"])
            check_manual(spec, item, manual)
        except ValueError as exc:
            # Same library category can include open-drain and multi-input parts.
            # Each alternative needs its own evidence, never transfer another pinout.
            rejected.append(item["mpn"] + " · " + str(exc))
            queries.append(dict(excluded=item["mpn"], reason=str(exc)))
            if len(rejected) == 3:
                break
        else:
            return item, queries, manual
    if rejected:
        raise ValueError("候选未通过手册核验。" + "；".join(rejected))
    raise ValueError("系统库中未找到有厂商、门类型、封装和完整订货号的候选。")


def terminals():
    return [dict(code=CONNECTORS["header", 4][0], ports=["VCC","GND","A","B"]),
            dict(code=CONNECTORS["screw", 2][0], ports=["Y","GND"])]


def research(spec):
    project = Project()
    version = project.initialize()
    with project.opened():
        candidate, queries, manual = discover(project, spec)
        codes = [candidate["code"], BYPASS, *(port["code"] for port in terminals())]
        rows = project.query(codes)
    ensure([row.get("code") for row in rows] == codes and all(map(complete, rows)), "缺少符号或焊盘")
    report = dict(schema="copperpact.library.v1", bridge=version, rows=rows,
                  retrieved=datetime.now(timezone.utc).isoformat())
    return candidate, queries, dict(report, sha256=digest(report)), manual


def check_manual(spec, candidate, manual):
    ensure(manual["mpn"] == candidate["name"] == candidate["mpn"]
           and spec.get("required_mpn", manual["mpn"]) == manual["mpn"]
           and manual["package"] == "SOT-23-5" and manual["truth"] == spec["truth"]
           == FUNCTIONS[spec["function"]][0], "手册功能、封装或料号不符")
    ensure(manual["mv"][0] <= spec["mv"] <= manual["mv"][1], "超出手册推荐工作电压")
    ensure(manual["idle_ua"] <= spec["available_ma"] * 1000, "静态电流已超过预算")


def synthesize(project_id, spec, candidate, queries, report, manual):
    check_manual(spec, candidate, manual)
    cap = evidence(BYPASS, ["1","2"])
    ensure(cap and cap["nf"] == manual["bypass_nf"] and cap["mv"][1] >= spec["mv"], "缺少去耦依据")
    ports = terminals()
    check_connectors([report], ports)
    code = candidate["code"]
    names = {"logic": ("U1", code), "decouple": ("C1", BYPASS)}
    names.update({f"port{i}": (f"J{i}", c["code"]) for i, c in enumerate(ports, 1)})
    rows = {r["code"]:r for r in report["rows"]}
    ensure(len(report["rows"]) == len(rows) == len(names) and
           rows.keys() == {c for _, c in names.values()}, "实测器件集合不符")
    ensure(all(rows[code][k] == candidate[k] for k in ("name","device","symbol","footprint")),
           "搜索结果与实测库身份不符")
    known = next(r for r in OBSERVED["rows"] if r["code"] == BYPASS)
    ensure(all(rows[BYPASS][k] == known[k] for k in ("name","device","symbol","footprint","pins")),
           "去耦器件身份不符")
    bindings = {}
    for k, row in rows.items():
        labels = dict(row["pins"])
        ensure(set(labels) == {str(i+1) for i in range(len(labels))}, "符号脚号不连续")
        bindings[k] = dict(name=row["name"], device=row["device"], footprint=row["footprint"],
                           roles=[labels[str(i+1)] for i in range(len(labels))])
    library = dict(schema="copperpact.bindings.v1", source=report["sha256"], parts=bindings)
    shapes = symbol_shapes([report], library)
    # Connect using EDA symbol labels, never the expected pin numbers.
    interface = dict(A="IN_A", B="IN_B", Y="OUT_Y", VCC="POWER", GND="GROUND")
    roles = bindings[code]["roles"]
    ensure(len(roles) == len(interface) and set(roles) == set(interface), "逻辑符号缺少必要端口")
    nets = {}
    groups = dict(logic=roles, decouple=["VCC","GND"])
    groups.update({f"port{i}":c["ports"] for i,c in enumerate(ports, 1)})
    for key, labels in groups.items():
        for number, label in enumerate(labels, 1):
            nets.setdefault(interface[label], []).append(f"{key}.{number}")
    study = dict(spec=spec, candidate=candidate, queries=queries, manual=manual, library=report["sha256"])
    design = dict(schema="copperpact.sheet.v2", name=spec["function"], project_id=project_id,
                  source=digest(study), parts={k:list(v) for k,v in names.items()}, nets=nets, nc=[],
                  layout=dict(sections=[[spec["function"], [["port1","logic","port2"],["decouple"]]]],
                              rails={"POWER":"Power", "GROUND":"AnalogGround"}))
    # Independent functional oracle: manual column + host connector specification.
    check = {"VCC":"POWER", "GND":"GROUND", "Y":"OUT_Y", "A":"IN_A", "B":"IN_B"}
    pins = {"U1":[code, *(check[manual["pins"][str(i)]] for i in range(1,6))],
            "C1":[BYPASS,"POWER","GROUND"], "J1":[ports[0]["code"],"POWER","GROUND","IN_A","IN_B"],
            "J2":[ports[1]["code"],"OUT_Y","GROUND"]}
    source = f"TI {manual['edition']} · DBV p.{manual['pages']['pins']} · 端口约定 v1 · {digest(study)}"
    oracle = dict(schema="copperpact.expected.v1", project_id=project_id, source=source, pins=pins)
    job = prepare(design, oracle, library, shapes=shapes)
    ensure(not design_check(job), "手册与 EDA 的逐脚连接不符")
    return job, study, source
