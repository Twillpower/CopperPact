"""Versioned engineering index. Only fixed public PDFs may be fetched, never a URL from a turn."""

from hashlib import sha256
from http.client import HTTPException
from time import monotonic
from urllib.request import HTTPRedirectHandler, build_opener

from .catalog import TI, PARTS, BYPASS, OBSERVED, OBSERVED_SHA256
from .contract import digest
from .modules import candidates, choose, route


DOCUMENTS = {
    "WCH": ("CH340DS1 2G · §3–6", "https://ftpmirror.your.org/pub/misc/bitsavers/components/wch/_dataSheets/CH340DS1.PDF",
            "890a42bfb4adec8e7dfd16dc8de1b240cf95a3b14b76a92a79473246529a9808"),
    "TI": ("SLLSEY3E · §5–7、§11", TI,
           "414d05cf8239e28e1785869a2f446bf09aaa10e509dbf303d9b123bdeb9d18e7"),
}

# Index by package marking. These independent checks describe components,
# not a board, placement, port assignment or a solved netlist.
INDEX = {
    "CH340E": ("WCH", "MSOP-10", 50, 2000000, "UD+ UD- GND RTS# CTS# TNOW VCC TXD RXD V3"),
    "THVD1410DR": ("TI", "SOIC-8 D", 1, 500000, "R RE# DE D GND A B VCC"),
    "THVD1450DR": ("TI", "SOIC-8 D", 1, 50000000, "R RE# DE D GND A B VCC"),
}

# LCEDA Pro 4.1.128 library observations, 2026-12-20. Identical pin counts
# alone cannot establish a connector's identity or footprint.
CONNECTORS = {
    ("header", 3): ("C124376", "B-2100S03P-A110", "8c5282bb0a03497ca34b12735e6b8dae", "28ec716cb96a485887b9d342b47ecf21"),
    ("header", 4): ("C124378", "B-2100S04P-A110", "03f2d26dc66a4070bdf551926e792598", "55a1ecf332f24bc1b8208f936e198213"),
    ("header", 5): ("C124379", "B-2100S05P-A110", "c8ade3d632234d6d8115ad343498eb8e", "5674daca25334cc8852b80aa853eefb5"),
    ("screw", 2): ("C8465", "WJ500V-5.08-2P", "ed83dade445541fd9e7b4ebd59966e33", "8968bbc397b14e199797e74eee3df70d"),
}


class Direct(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def retrieve(vendor, online):
    edition, url, expected = DOCUMENTS[vendor]
    record = dict(edition=edition, url=url, sha256=expected, status="本地资料索引")
    if not online:
        return record
    deadline = monotonic() + 12
    try:
        with build_opener(Direct()).open(url, timeout=8) as response:
            if response.status != 200 or response.geturl() != url:
                raise OSError
            fingerprint = sha256()
            total = 0
            while chunk := response.read1(65536):
                if not total and not chunk.startswith(b"%PDF-"):
                    raise OSError
                total += len(chunk)
                if total > 4_000_000 or monotonic() > deadline:
                    raise OSError
                fingerprint.update(chunk)
    except (OSError, HTTPException):
        record["status"] = "未能在线核对，采用本地资料索引"
        return record
    if fingerprint.hexdigest() != expected:
        raise ValueError(edition + " 的在线文件已变更，请先复核资料版本。")
    record["status"] = "在线 PDF 摘要一致"
    return record


def select(spec, online):
    path = route(spec["source"], spec["target"])
    if not path:
        raise ValueError("没有支持这两个端口的转换路径。")
    if digest(OBSERVED) != OBSERVED_SHA256:
        raise ValueError("器件库引脚证据已变化。")
    docs, parts, options, allocations, basis = {}, {}, [], {}, {}
    for module in path:
        rows = candidates(spec, module)
        for row in rows:
            fact = row["evidence"]
            if not fact or fact["mpn"] not in INDEX:
                raise ValueError("缺少已核对的器件资料或引脚 " + row["code"])
            vendor, package, low, high, pins = INDEX[fact["mpn"]]
            observed = next(r for r in OBSERVED["rows"] if r["code"] == row["code"])
            voltage = [5000, 5000] if vendor == "WCH" else [3000, 5500]
            if (fact["manufacturer"] != vendor or fact["package"] != package or fact["mv"] != voltage
                    or fact.get("min_bps", 1) != low or fact["max_bps"] != high
                    or pins.split() != [p[1] for p in observed["pins"]]):
                raise ValueError("资料与目录或实测脚序冲突 " + row["code"])
            if vendor not in docs:
                docs[vendor] = retrieve(vendor, online)
            options.append(dict(code=row["code"], mpn=fact["mpn"], package=package, vendor=vendor,
                                mv=voltage, min_bps=low, max_bps=high, excluded=row["excluded"]))
        chosen, _ = choose(rows, "rate_fit")
        if chosen is None:
            raise ValueError("没有符合供电与速率的器件，请复核电压、速率和模块能力。")
        part = chosen["evidence"]
        parts[module] = part["code"]
        # Planning allowances, not a guaranteed worst-case operating current.
        # Reserve 25% above the reference estimates, rounding up to whole mA.
        if part["manufacturer"] == "WCH":
            ma = 20
            basis[module] = "5 V 正常工作 ICC 上限 20 mA，不含外部负载"
        else:
            ma = 3 + (spec["mv"] + 53) // 54
            basis[module] = "空载预算 3 mA，加电源电压 / 54 Ω 的负载估计"
        allocations[module] = (ma * 5 + 3) // 4
    return dict(documents=docs, candidates=options, selected=parts, allocations_ma=allocations,
                bypass=dict(code=BYPASS, **PARTS[BYPASS]),
                basis=basis, assumptions="参考估算再留 25%，未核动态、短路、USB 枚举或温升。")


# Board-level mating contracts are separate from the planner's endpoint names.
# UART is always labelled from the upstream host's point of view.
MATING = {
    "usb": ("header", ("POWER", "USB.DM", "USB.DP", "GROUND")),
    "uart": ("header", ("UART.TX", "UART.RX", "UART.ENABLE", "POWER", "GROUND")),
    "rs485": ("screw", ("RS485.A", "RS485.B")),
}

SIGNALS = {
    "UD+": "USB.DP", "UD-": "USB.DM", "GND": "GROUND", "VCC": "POWER",
    "RTS#": None, "CTS#": None, "V3": "BRIDGE.V3",
    "TNOW": "UART.ENABLE", "TXD": "UART.TX", "RXD": "UART.RX",
    "D": "UART.TX", "R": "UART.RX", "RE#": "UART.ENABLE", "DE": "UART.ENABLE",
    "A": "RS485.A", "B": "RS485.B",
}


def reference(spec, study):
    """Compile an oracle from vendor pin designations before circuit synthesis."""
    pins = {}
    for i, code in enumerate(study["selected"].values(), 1):
        roles = INDEX[PARTS[code]["mpn"]][-1].split()
        pins[f"U{i}"] = [code, *(SIGNALS[r] for r in roles)]
    n = 0
    for code in study["selected"].values():
        for role in INDEX[PARTS[code]["mpn"]][-1].split():
            if role in ("VCC", "V3"):
                n += 1
                pins[f"C{n}"] = [BYPASS, SIGNALS[role], "GROUND"]
    if PARTS[BYPASS]["nf"] != 100 or PARTS[BYPASS]["mv"][1] < spec["mv"]:
        raise ValueError("去耦电容参数不符。")
    for i, port in enumerate((spec["source"], spec["target"]), 1):
        family, order = MATING[port]
        if i == 2 and port == "uart":
            order = order[:3]  # Shared reference is on the supply header.
        pins[f"J{i}"] = [CONNECTORS[family, len(order)][0], *order]
    sources = [d["edition"] for d in study["documents"].values()]
    return dict(source="、".join(sources) + " · 端口约定 v1 · " + digest(study), pins=pins)


def check_connectors(reports, connectors):
    for connector in connectors:
        code = connector["code"]
        expected = next(data for data in CONNECTORS.values() if data[0] == code)
        for report in reports:
            for row in report["rows"]:
                if row["code"] == code and (tuple(row.get(k) for k in ("code", "name", "device", "footprint"))
                                            != expected or any(k != name for k, name in row["pins"])):
                    raise ValueError("端子型号、脚序或封装与核对记录不符 " + code)
