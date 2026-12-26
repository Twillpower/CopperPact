"""Read public TI logic manuals. Reject missing, ambiguous or inconsistent evidence."""

from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
import re
import subprocess
import sys
from urllib.request import build_opener

from .datasheets import Direct
from .manual_fetch import Unavailable, fetch_pdf
from .sheet import ensure

FAMILY = "SN74LVC1G"
ORDER = re.compile(r"(" + FAMILY + r"[0-9]{2,3})DBVR")
INPUTS = tuple(product("LH", repeat=2))


def truth(rows):
    # X is a don't-care. Never resolve a contradictory table by row order.
    values = {}
    for a, b, y in rows:
        ensure(a in ("L", "H", "X") and b in ("L", "H", "X") and y in ("L", "H"), "真值表符号未知")
        for pair in INPUTS:
            if a in ("X", pair[0]) and b in ("X", pair[1]):
                ensure(values.setdefault(pair, y) == y, "真值表存在冲突")
    ensure(len(values) == 4, "真值表不完整")
    return "".join("1" if values[p] == "H" else "0" for p in INPUTS)


def unpack(pages, mpn):
    """Only recognized DBV columns, recommended VCC and complete AB→Y tables."""
    match = ORDER.fullmatch(mpn)
    ensure(match and 0 < len(pages) <= 80, "不支持此手册或封装")
    model = match[1]
    facts, sources = {}, {}

    def add(key, value):
        ensure(facts.setdefault(key, value) == value, "手册内证据冲突 " + key)
        sources.setdefault(key, page)

    for page, raw in enumerate(pages, 1):
        lines = [" ".join(l.split()) for l in raw.replace("μ", "µ").splitlines() if l.strip()]
        text = "\n".join(lines)
        if page == 1:
            ensure(re.search(r"\b" + model + r"\b", text) and any("Texas Instruments" in p for p in pages[:3]),
                   "手册封面型号或厂商不符")
            ensure(re.search(r"\bSingle 2-Input\b", text, re.I)
                   and not re.search(r"open[- ]drain|Schmitt", text, re.I),
                   "手册未确认普通双输入单门，或输出需要额外电路")
        for edition in re.findall(r"\bSC[A-Z]{2}\d{2,5}[A-Z]{0,3}(?= [–-] )", text):
            add("edition", edition)
        if re.search(r"^" + mpn + r" Active Production SOT-23 \(DBV\) \| 5\b", text, re.M):
            add("package", "SOT-23-5")
        if "Pin Configuration and Functions" in text and "DBV" in text:
            # In one table family the package names occupy a separate header
            # line. In the other, a separate numbered table covers DBV.
            for i, line in enumerate(lines):
                if re.match(r"^(?:NAME )?DBV,", line) and "PIN" in lines[max(0, i-4):i]:
                    pairs = re.findall(r"^(A|B|Y|VCC|GND) ([1-5]) ", "\n".join(lines[i+1:i+11]), re.M)
                elif line == "NO. NAME" and "Table 4-1. Pin Functions" in lines[max(0, i-4):i]:
                    pairs = re.findall(r"^[1-5] (?:A|B|Y|VCC|GND) ", "\n".join(lines[i+1:i+6]), re.M)
                    pairs = [(s.split()[1], s[0]) for s in pairs]
                else:
                    continue
                ensure(len(pairs) == 5 and {k for k, v in pairs} == {"A","B","VCC","GND","Y"}
                       and {v for k, v in pairs} == set("12345"), "DBV 引脚列不完整")
                add("pins", {v:k for k, v in pairs})
        for voltage in re.finditer(r"^\d+\.\d+ Recommended Operating Conditions\n"
                                   r"(?:[^\n]*\n){1,4}Operating ([0-9.]+) ([0-9.]+)\n"
                                   r"VCC (?:\(1\) )?Supply voltage V$", text, re.M):
            mv = [Decimal(v)*1000 for v in voltage.groups()]
            ensure(0 < mv[0] < mv[1] and all(int(v) == v for v in mv), "推荐供电范围无效")
            add("mv", list(map(int, mv)))
        if "Function Table" in text:
            for i, line in enumerate(lines):
                if not re.fullmatch(r"A B Y(?:\(\d\))?", line):
                    continue
                table = []
                for item in lines[i+1:]:
                    if not re.fullmatch("[HLX] [HLX] [HL]", item):
                        break
                    table.append(item.split())
                add("truth", truth(table))
        if re.search(r"\b0\.1\s*µF (?:bypass capacitor )?is recommended", text) and "bypass" in text:
            add("bypass_nf", 100)
        if re.search(r"\bICC VI = (?:VCC|5\.5 ?V) or GND,? IO = 0 ", text):
            currents = re.findall(r"^ICC VI = [^\n]*? (\d+) (\d+) µA$", text, re.M)
            currents += re.findall(r"^[–-]40°C to \d+°C (\d+)\nICC VI = [^\n]+ µA\n"
                                   r"[–-]40°C to \d+°C (\d+)$", text, re.M)
            if currents:
                add("idle_ua", max(int(v) for row in currents for v in row))
    missing = {"edition","package","pins","mv","truth","bypass_nf","idle_ua"} - facts.keys()
    ensure(not missing, "数据手册缺少可识别的表项 " + ", ".join(sorted(missing)))
    return dict(mpn=mpn, pages=sources, **facts)


# Static helper only. PDF bytes are stdin data. Do not load an executable
# from a search result or put document content in a command or model prompt.
_READER = """
import json,sys,pymupdf
with pymupdf.open(stream=sys.stdin.buffer.read(),filetype='pdf') as doc:
    if not 1 <= len(doc) <= 80 or doc.needs_pass: raise ValueError()
    pages=[]
    for page in doc:
        text=page.get_text(sort=sys.argv[1]=="sorted")
        if len(text)>60000: raise ValueError()
        pages.append(text)
    print(json.dumps(pages))
"""


def read_pdf(raw, *, ordered=True):
    try:
        # A frozen Windows executable is the installer, not a Python interpreter.
        interpreter = sys.executable
        if getattr(sys, "frozen", False):
            from shutil import which
            interpreter = which("python.exe")
            if not interpreter:
                raise ValueError("需要带 PyMuPDF 的 Python")
        p = subprocess.run([interpreter, "-B", "-P", "-X", "utf8", "-c", _READER,
                            "sorted" if ordered else "stream"],
                           input=raw, capture_output=True, timeout=20, check=True)
        return json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("无法解析 PDF，请核对 Python 环境中的 PyMuPDF 及文档格式。") from exc


def consult(mpn):
    order = ORDER.fullmatch(mpn)
    ensure(order, "未知系列或订货后缀")
    pages, evidence = ti_pages(order[1])
    return dict(unpack(pages, mpn), **evidence)


def ti_pages(family, *, ordered=True):
    ensure(re.fullmatch(r"[A-Z0-9]{3,24}", family), "手册系列名称不合法")
    url = "https://www.ti.com/lit/ds/symlink/" + family.lower() + ".pdf"
    try:
        raw, attempts = fetch_pdf(url, build_opener(Direct()), timeout=20, budget=120, limit=6_000_000)
    except Unavailable as exc:
        raise ValueError(f"未能读取 TI 公开 PDF（{exc}），本轮不沿用历史手册。") from None
    ensure(raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF"), "手册 PDF 格式异常或不完整")
    return read_pdf(raw, ordered=ordered), dict(url=url, sha256=sha256(raw).hexdigest(), attempts=attempts)
