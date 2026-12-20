"""Read-only evidence for fixed LDOs. Never install a model from a new manual."""
import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from .logic_manual import read_pdf, ti_pages
from .sheet import ensure
from .ti_power import Tables


def packages(t, family, package, order):
    pattern = (r"\b([A-Z][A-Z0-9.]+) Active Production ([A-Z0-9 -]{2,24}) "
               r"\(([A-Z]{3})\) \| (\d+)\b")
    types, orders = set(), {}
    for i, page in enumerate(t.pages, 1):
        for mpn, kind, code, count in re.findall(pattern, page):
            if code != package or not mpn.startswith(family.removesuffix("P")):
                continue
            ensure(package in mpn, "订货号与封装不一致")
            orders.setdefault(mpn, i)
            types.add((kind, int(count)))
    ensure(len(types) == 1 and (not order or order in orders), "无匹配的在产订货号或封装冲突")
    kind, count = types.pop()
    ensure(5 <= count <= 12, "尚未支持此封装脚数")
    return kind, count, ({order: orders[order]} if order else orders)


def pinout(t, package, kind, count):
    # Older editions use package styles, newer ones use drawing codes.
    header, = t.row("pins", r"Pin Functions PIN (?:TYPE|I/O) DESCRIPTION NAME (?:NO\. )?"
                    r"((?:(?!EN |IN |NC |OUT |GND )[A-Z][A-Z0-9]{2,7} )+)")
    page = t.pages[t.evidence["pins"] - 1]
    columns = header.split()
    key = package if package in columns else kind.split("-")[0]
    ensure(columns.count(key) == 1, "无法唯一定位封装列")
    if key != package:
        t.row("package_style", rf"\b{package} \[({key})\]")
    col = columns.index(key) + 1
    cell = r" (—|N/A|\d{1,2}(?:, \d{1,2})*)"
    rows = re.findall(r"\b([A-Z]{2,8})" + cell * len(columns) + r" (?:I|O|—) ", page)
    pins = {}
    for row in rows:
        if row[col] in ("—", "N/A"):
            continue
        for num in row[col].split(", "):
            ensure(num not in pins, "引脚重复")
            pins[num] = row[0]
    ensure(set(pins) == {str(n) for n in range(1, count + 1)}
           and set(pins.values()) <= {"IN", "GND", "EN", "OUT", "NC"}
           and all(list(pins.values()).count(x) == 1 for x in ("IN", "GND", "EN", "OUT")),
           "引脚不完整或并非支持的固定输出 LDO")
    return pins


def ratings(t):
    # Confine the search to the recommended table, even if absolute ratings
    # are on the same PDF page. Fail closed on unfamiliar row descriptions.
    body, = t.row("operating", r"Recommended Operating Conditions [^:]{0,120}?"
                  r"MIN (?:NOM )?MAX UNIT (.+?)(?= \d+\.\d+ [A-Z][a-z]{2,}| www\.ti\.com|$)")
    def pair(label, unit):
        hits = re.findall(r"\b"+label+r" (\d+(?:\.\d+)?) (\d+(?:\.\d+)?) (m?"+unit+r")\b", body)
        ensure(len(hits) == 1, "推荐工作条件缺失或冲突 "+label)
        lo, hi, scale = hits[0]
        values = [Decimal(x) * (1 if scale.startswith("m") else 1000) for x in (lo, hi)]
        ensure(0 <= values[0] < values[1] and all(x == int(x) for x in values), "推荐值单位或顺序异常")
        return list(map(int, values))
    vin = pair(r"VIN(?: Input voltage)?", "V")
    current = pair(r"IOUT(?: Output current)?", "A")
    ensure(vin[0] > 0 and current[0] == 0, "输入范围或最小负载异常")
    return vin, current[1]


def parse(pages, family, package, order=None):
    ensure(re.fullmatch(r"[A-Z0-9]{3,24}", family) and re.fullmatch("[A-Z]{3}", package),
           "无效的系列或封装代码")
    t = Tables(pages)
    edition, = t.row("edition", rf"\b{family} (S[A-Z]{{3}}[A-Z0-9]{{3,5}}) [–-]")
    kind, count, orders = packages(t, family, package, order)
    pins = pinout(t, package, kind, count)
    vin, ma = ratings(t)
    return dict(family=family, edition=edition, package=package, style=kind, active_order_pages=orders,
                numbered_pins=pins, vin_mv=vin, max_output_ma=ma, pages=t.evidence,
                write_allowed=False, model_allowed=False,
                review="需另核输出档位、压差、散热焊盘、热限制和外围电路")


def review(family, package, order=None, pdf=None):
    if pdf is None:
        pages, source = ti_pages(family, ordered=False)
    else:
        with Path(pdf).open("rb") as stream:
            raw = stream.read(6_000_001)
        ensure(len(raw) <= 6_000_000 and raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF"),
               "本地手册超过 6 MB 或 PDF 不完整")
        pages = read_pdf(raw, ordered=False)
        source = dict(local=True, sha256=sha256(raw).hexdigest())
    return dict(parse(pages, family, package, order), source=source)


def lookup(chat, text):
    ensure(chat.online, "查阅手册需要 --datasheets")
    match = re.fullmatch(r"(?:请)?查阅\s*TI\s+([A-Z0-9]{3,24})\s+([A-Z]{3})"
                         r"(?:\s+([A-Z0-9.]{3,40}))?\s*手册[。]?", text.strip().upper())
    ensure(match, "请按「查阅 TI 系列 封装代码 手册」输入，可在封装代码后加订货号")
    family, package, order = match.groups()
    pdf = None
    if chat.ti_assets:
        folder = Path(chat.ti_assets).resolve()
        pdf = (folder/(family.lower()+".pdf")).resolve()
        ensure(pdf.parent == folder and pdf.is_file(), "指定资料目录缺少该系列手册")
    report = review(family, package, order, pdf)
    pages = report["pages"]
    items = sorted(report["active_order_pages"].items())
    pins = " · ".join(f"{k} {v}" for k,v in sorted(report["numbered_pins"].items(),
                                                   key=lambda kv:int(kv[0])))
    lo, hi = report["vin_mv"]
    chat.revise()
    chat.view = dict(review=report)
    chat.history.append(dict(role="user", text=text))
    chat.note(f"只读手册 · {family} {report['edition']} · {package}\n"
              f"第 {pages['operating']} 页，推荐输入 {lo}～{hi} mV，输出上限 {report['max_output_ma']} mA。\n"
              f"第 {pages['pins']} 页，{pins}。\n"
              f"手册列出 {len(items)} 个匹配在产项，{items[0][0]} 见第 {items[0][1]} 页。\n"
              f"{report['review']}。未授权出图或执行模型。\n"
              f"{report['source'].get('url','本地资料')} · SHA-256 {report['source']['sha256']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("family", type=str.upper)
    parser.add_argument("--package", required=True, type=str.upper)
    parser.add_argument("--order", type=str.upper)
    parser.add_argument("--pdf", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(review(**vars(args)), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(1, str(exc)+"\n")


if __name__ == "__main__":
    main()
