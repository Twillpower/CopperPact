"""Small reusable interface rules. Evidence quotes are always from the user's turns."""

import re

_PORT = re.compile(r"USB(?:-C)?|UART|RS[- ]?485|RS[- ]?232|SPI|I2C|CAN(?: FD)?|以太网", re.I)
_PATTERNS = {
    "interface": _PORT,
    "supply": re.compile(r"(?:USB(?:-C)?|电池|外部|独立|总线|\d+(?:\.\d+)?\s*V)\s*供电", re.I),
    "duplex": re.compile(r"(?:两线|四线)?(?:半|全)双工"),
    "isolation": re.compile(r"(?:不需要|不要求|无需|不用|非|无|不|需要|要求|必须)?(?:完全|电气)?隔离"),
    "ground": re.compile(
        r"(?:(?P<forbidden>不允许|严禁|禁止|不能|不得|不可|不要|不许|不应|避免|切勿|不)\s*"
        r"(?:(?:两侧|双方|两端|输入端?\s*[与和]?\s*输出端?)\s*)?)?"
        r"(?:直接\s*)?(?:共地|共用地线?)"),
    # Preserve the full quantity before trying a unitless baud rate. Retain signs
    # and grouping marks so malformed input cannot silently become a smaller rate.
    "rate": re.compile(
        r"(?<![a-z0-9_.+−-])(?:波特率\s*(?:[为是:：=]\s*)?)?(?:[+−-]\s*)?"
        r"(?:\d+,)*\d+(?:\.\d+)?\s*[kmg]?(?:bps|bit/s|baud|波特)(?![a-z0-9_/])"
        r"|波特率\s*(?:[为是:：=]\s*)?\d+(?!\d|,\d|\s*[a-z0-9_./+−-])", re.I),
    "termination": re.compile(r"[^，。,；\n]{0,12}终端(?:电阻|匹配)?[^，。,；\n]{0,12}"),
    "direction": re.compile(r"(?:自动|手动|软件|硬件|RTS)(?:控制)?(?:收发)?方向|自动收发", re.I),
    "preserve": re.compile(r"(?:保留|锁定|不改动|不要移动)[^，。,；\n]+"),
    "budget": re.compile(r"(?:预算|成本)[^，。,；\n]*\d+(?:\.\d+)?\s*(?:元|美元|CNY|USD)", re.I),
}


def inspect(turns):
    facts, latest, conflicts, questions = [], {}, [], []
    ports = set()
    for n, text in enumerate(turns, 1):
        for key, pattern in _PATTERNS.items():
            for match in pattern.finditer(text):
                quote = match[0]
                item = dict(kind=key, quote=quote, source_turn=n, start=match.start(),
                            id=f"t{n}-{key}-{match.start()}")
                if key == "interface":
                    ports.add(re.sub("[- ]", "", quote.upper()))
                if key in ("isolation", "ground"):
                    item["value"] = (match["forbidden"] is None if key == "ground"
                                     else not quote.startswith(("不", "非", "无")))
                    previous = latest.get(key)
                    if previous and item["value"] != previous["value"]:
                        if re.search("改为|改成|以此为准|取消", text):
                            item["replaces"] = previous["id"]
                        else:
                            questions.append(f"请确认“{previous['quote']}”与“{quote}”以哪项为准。")
                latest[key] = item
                facts.append(item)

    if all(latest.get(k, {}).get("value") for k in ("isolation", "ground")):
        conflicts.append(dict(reason="要求隔离的两侧不能直接共地",
                              sources=[latest[k] for k in ("isolation", "ground")]))
    if ports and "supply" not in latest:
        questions.append("由哪个端口或电源供电？")
    if "RS485" in ports:
        for key, question in (
            ("duplex", "总线采用两线半双工还是四线全双工？"),
            ("isolation", "接口两侧是否要求隔离？"),
            ("rate", "最高通信速率是多少？"),
            ("direction", "收发方向如何控制？"),
            ("termination", "终端电阻如何配置？"),
        ):
            if key not in latest and not (key == "direction" and "全双工" in latest.get("duplex", {}).get("quote", "")):
                questions.append(question)
    if re.search(r"^(?:我想|请|帮我|我要)?(?:做|设计|制作)?(?:一个|一块)?(?:控制板|板子|电路板)[。！]?$", turns[0]):
        if not ports:
            questions.append("要控制什么对象，通过什么接口连接？")
        if "supply" not in latest and not ports:
            questions.append("供电来源和电压范围是什么？")
    return facts, conflicts, questions
