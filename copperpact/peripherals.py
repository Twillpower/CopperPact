"""Identify additional hardware obligations without assuming a board template."""
import re
from decimal import Decimal

UNSUPPORTED = frozenset({"processor_integration", "analog_front_end", "additional_io", "bus_transceiver"})


_BOARD = re.compile(r"系统板|主控板|最小系统|裸片|核心板|处理器板")
_CHIP = re.compile(r"(?<![a-z0-9_])(?=[a-z0-9_-]*\d)[a-z][a-z0-9_-]{2,31}"
                   r"(?=\s*(?:系统板|主控板|裸片|最小系统|处理器|核心板))", re.I)
_ANALOG = re.compile(r"(?<![A-Za-z])ADC\d*|模拟(?:量)?输入|模数转换|(?:电压|模拟量)?采样", re.I)
_EXTRA = re.compile(r"(?<![A-Za-z])(?:PWM|DAC|GPIO)\d*|(?:数字|开关|模拟)(?:量)?输出|(?:数字|开关)(?:量)?输入", re.I)
_CHANNELS = re.compile(r"(?:\d+|[一二两三四五六七八九十百]+)\s*(?:路|通道)")
# Limit the scope of a range to its clause. A power input in another clause
# remains a power input, even when both quantities use the same unit.
_CLAUSE = re.compile(r"[^，,；;。！？\n]+")
_VALUE = r"[+−-]?\d{1,8}(?:\.\d{1,3})?"
_RANGE = re.compile(rf"(?<![\d.+−-])({_VALUE})\s*(mV|V|伏)?\s*(?:到|至|[-–—~～])\s*"
                    rf"({_VALUE})\s*(mV|V|伏)(?![a-z0-9])", re.I)
_BUS = re.compile(r"(?<![a-z])CAN(?:\s*FD)?(?![a-z])", re.I)


def _mv(value, unit):
    return Decimal(value.replace("−","-")) * (1 if unit.lower()=="mv" else 1000)


def inspect_peripherals(turns):
    facts, questions, gaps, ranges = [], [], [], {}
    for n, text in enumerate(turns, 1):
        def add(kind, m, **values):
            facts.append(dict(kind=kind, quote=m[0], start=m.start(), source_turn=n,
                              id=f"t{n}-{kind}-{m.start()}", **values))

        for kind, pattern in (("integration", _BOARD), ("processor", _CHIP),
                              ("additional_io", _EXTRA), ("sampling", _ANALOG)):
            for match in pattern.finditer(text):
                add(kind, match)
        for clause in _CLAUSE.finditer(text):
            start, end = clause.span()
            analog = _ANALOG.search(clause[0])
            bus = _BUS.search(clause[0])
            if analog or bus or _EXTRA.search(clause[0]):
                for count in _CHANNELS.finditer(text, start, end):
                    add("channels", count, role="sampling" if analog and not bus else
                        "bus" if bus and not analog else "io")
            if not analog or re.search("供电|电源|功率|吸收|持续负载", clause[0]):
                continue
            for m in _RANGE.finditer(text, start, end):
                low, high = _mv(m[1], m[2] or m[4]), _mv(m[3], m[4])
                if low >= high or low != int(low) or high != int(high):
                    questions.append("请核对采样量程的上下限及单位，需按整毫伏递增。")
                    continue
                add("analog_range", m, mv=[int(low), int(high)])
                ranges.setdefault(n, []).append(m.span())

    kinds = {f["kind"] for f in facts}
    text = "，".join(turns)
    if "integration" in kinds:
        gaps.append("processor_integration")
        if "processor" not in kinds:
            questions.append("请提供处理器的准确型号和封装，或指定核心板接口资料。")
        if not re.search("启动|存储|flash|emmc|sd卡", text, re.I):
            questions.append("启动介质、存储容量与下载方式有什么要求？")
        if not re.search("参考设计|原理图|引脚表|复用表", text):
            questions.append("有可核对的参考设计、供电时序和引脚复用表吗？")
    if "additional_io" in kinds:
        gaps.append("additional_io")
    if "sampling" in kinds:
        gaps.append("analog_front_end")
        if not any(f.get("role")=="sampling" for f in facts):
            questions.append("采样通道数是多少？")
        if not ranges:
            questions.append("各采样通道的量程、单位和参考端是什么？")
        if not re.search(r"\d+\s*(?:位|bits?)", text, re.I):
            questions.append("采样分辨率需要多少位？")
        if not re.search(r"\d+\s*[kM]?(?:SPS|Hz|次/秒|S/s)", text, re.I):
            questions.append("每通道所需的采样率是多少？")
    if _BUS.search(text) and ("integration" in kinds or "sampling" in kinds):
        gaps.append("bus_transceiver")
        if not re.search(r"\d+\s*[kmg]?(?:bps|bit/s|波特)", text, re.I):
            questions.append("总线协议版本、速率与终端匹配有什么要求？")
        if "隔离" in text and not re.search("无隔离|非隔离|无需隔离|隔离电源|隔离耐压", text):
            questions.append("隔离边界、耐压要求与隔离侧电源如何确定？")
    return facts, questions, gaps, ranges
