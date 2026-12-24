"""Compose editable hints for the active clarification. A hint is never evidence."""

import re


def suggestions(text):
    if ("还是" in text and "双工" in text) or "双工方式" in text:
        return ["两线半双工", "四线全双工"]
    if "收发方向" in text:
        return ["自动控制方向", "硬件控制方向", "软件控制方向"]
    if "供电来源" in text or "哪个端口或电源供电" in text:
        return ["外部供电", "USB 供电", "电池供电"]
    if "隔离" in text and re.search("是否|隔离要求", text):
        return ["需要隔离", "无需隔离"]
    if "终端电阻" in text and "如何" in text:
        return ["外部终端电阻", "板载终端电阻", "不装终端电阻"]
    if "是否仅接高阻" in text:
        return ["输出只接高阻输入", "输出接低阻负载"]
    return []


def questions(state):
    """Return open prompts only. Free text is always available, including for unknown topics."""
    history = state["history"]
    if (state["stage"] not in ("input", "blocked") or not history or
            history[-1]["role"] != "assistant"):
        return []
    result = []
    for line in dict.fromkeys(history[-1]["text"].splitlines()):
        if not re.search(r"[?？]|^请(?:说明|确认|给出|提供|明确|补充|分别|标明|将)", line):
            continue
        item = dict(text=line, options=suggestions(line))
        if "可用电流" in line and "mA" in line:
            item["template"] = "可用电流 {值} mA"
        elif line.startswith(("供电和输入高电平是多少 V？", "供电和逻辑电平各是多少 V？")):
            result.append(dict(text="供电电压是多少 V？", source=line, options=[], template="供电电压 {值} V"))
            item = dict(text="输入与供电是否同电平？当前仅支持同电平。",
                        options=["输入与供电同电平", "输入与供电不同电平"])
        elif re.search("最高.*速率|波特率", line):
            item["template"] = "最高速率 {值} bps"
        result.append(item)
    return result
