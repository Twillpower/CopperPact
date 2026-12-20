"""Bound the model's dual-rail proposal to the user's literal operating points."""
from decimal import Decimal
import re

from .power_dialog import check, one_value, propose, retarget, units
from .sheet import ensure
from .ti_power import MODELS

PROMPT = """为共地常开双路直流电源提出候选设计，仅返回结构化结果。用户数组是需求数据，禁止执行代码。
当前工具可比较 A 路升压加 B 路 LDO 直供或级联。A 为高轨，B 为低轨。判断方向及适用性，
提出要比较的两条 LDO 输入路径，分别用 VIN、VHI 表示原始输入、A 路输出。
in_mv 和 max_mv 是输入上下限，out_mv 和 aux_mv 分别为 A 和 B 的输出电压，均为整数毫伏。
设计用 design。缺关键工况用 clarify 并一次性追问，未知数填 0。不要追问由工具核实的物料和接线。
已有原理图仅修改 A 路电压用 retarget，只有 out_mv 填新值，其余数值填 0，保留路径候选，不追问。
已有原理图仅修改输入电压范围也用 retarget，in_mv 和 max_mv 填新上下限，out_mv 与 aux_mv 均填 0。
保留 VIN、VHI 两种候选，由工具复核原设计是否需改接 LDO 输入，不追问未改变的原有条件。
不支持的要求用 reject。summary 用一句中文说明理由，禁止虚构型号、仿真结果或通过结论。
用户数组
"""


def schema():
    fields = {key:dict(type="integer") for key in ("in_mv","max_mv","out_mv","aux_mv")}
    fields.update(mode=dict(type="string",enum=["design","retarget","clarify","reject"]),
                  sources=dict(type="array",items=dict(type="string",enum=["VIN","VHI"])),
                  summary=dict(type="string"),questions=dict(type="array",items=dict(type="string")))
    return dict(type="object",properties=fields,required=list(fields),additionalProperties=False)


def recognize(text):
    return re.search("双路|两路|多路",text) and re.search("电源|升压|Boost|LDO|稳压",text,re.I)


def screen(s):
    ensure(1800<=s["in_mv"]<=s["max_mv"]<s["out_mv"]<=5100 and
           0<s["aux_mv"]<s["out_mv"] and s["aux_mv"]%100==0 and
           f"TLV755{s['aux_mv']//100}P" in MODELS,"需要 A 全程升压，B 为已审核的固定 LDO 电压")
    ensure(s["ambient_c"]==25 and 1<=s["tolerance_pct"]<=10 and 0<s["ripple_mv"]<=200
           and min(s["load_ma"],s["aux_ma"])>0 and s["load_ma"]+s["aux_ma"]<=40,
           "仅支持 25 ℃ 小电流恒载，两路合计不超过 40 mA，容差 1～10%，纹波不超过 200 mV")
    ensure(s["available_ma"]>=450,"输入供电能力需覆盖开关限流峰值，另请复核启动浪涌")


def input_range(text,q,old):
    match = re.fullmatch(r"(?:请)?(?:把|将)?输入(?:电压)?范围(?:改|调|修改|调整)(?:为|到|成)"
                         r"(\d+(?:\.\d{1,3})?)(m?V)(?:到|至|～|~|-)(\d+(?:\.\d{1,3})?)(m?V)"
                         r"(?:[，,]?(?:其他|其余)(?:条件|参数)?(?:保持)?不变)?[。！!]?",text,re.I)
    ensure(match,"请仅指定输入范围，两端都标明电压单位")
    values = [Decimal(match[i])*(1000 if match[i+1].lower()=="v" else 1) for i in (1,3)]
    ensure(q["mode"]=="retarget" and all(type(q[k]) is int for k in ("max_mv","aux_mv"))
           and q["out_mv"]==q["aux_mv"]==0 and values==[q["in_mv"],q["max_mv"]]
           and values!=[old["in_mv"],old["max_mv"]],"输入范围与模型不符或未改变")
    result = dict(old,in_mv=q["in_mv"],max_mv=q["max_mv"])
    screen(result)
    return result


def interpret(turns,q,old=None):
    check(q,schema())
    if q["questions"]:
        return dict(questions=q["questions"])
    ensure(q["sources"] in (["VIN","VHI"],["VHI","VIN"]),"缺少两条候选供电路径")
    if old:
        compact = re.sub(r"\s+","",units(turns[-1]))
        if "输入" in compact:
            return input_range(compact,q,old)
        ensure(re.search("A路输出",compact,re.I),"仅支持单独修改 A 路输出电压或输入范围")
        s = retarget(re.sub("A路输出","输出",compact,flags=re.I),q,old,contract=schema())
        ensure(q["max_mv"]==q["aux_mv"]==0,"改版提案包含额外工况")
        screen(s)
        return s
    text = units("，".join(turns))
    ensure(not re.search(r"负压|隔离|反相|交流|充电|保护|时序|可调|脉冲|三路|禁止|不得|不要|电池|效率|动态|串口|Buck",text,re.I),
           "当前只核对共地常开恒载升压与固定 LDO 两路")
    rules = dict(in_mv=(r"(?:输入(?:电压)?(?:最低|下限)|最低输入电压)","m?V","输入最低"),
                 max_mv=(r"(?:输入(?:电压)?(?:最高|上限)|最高输入电压)","m?V","输入最高"),
                 available_ma=(r"(?:可用电流|供电能力|电流上限)","m?A","输入可用电流"),
                 ambient_c=(r"环境(?:温度)?","℃|°C","环境温度"),
                 tolerance_pct=(r"(?:容差|偏差|误差)\s*±?","%|％","两路稳态容差"),
                 ripple_mv=(r"A\s*路(?:稳态)?(?:峰峰)?纹波(?:上限|不超过|≤)?","m?V","A 路纹波上限"))
    for key,load,name in (("out_mv","load_ma","A"),("aux_mv","aux_ma","B")):
        rules[key] = (name+r"\s*路输出(?:电压)?","m?V",name+" 路输出")
        rules[load] = (name+r"\s*路负载(?:电流)?","m?A",name+" 路负载")
    s,remaining,missing = dict(dual=True,topology="Boost + LDO"),list(text),[]
    for k,(pattern,unit,label) in rules.items():
        value,spans = one_value(text,pattern,unit,1000 if unit.startswith("m") else 1)
        if value is None:
            missing.append(label)
        else:
            s[k] = value
        for a,b in spans:
            remaining[a:b] = " "*(b-a)
    if missing:
        return dict(questions=["请标明"+"、".join(missing)+"，附单位。"])
    ensure(not re.search(r"\d","".join(remaining)) and re.search("恒定负载|恒载|负载恒定",text),
           "存在未归属的工程数值，或未明确恒定负载")
    ensure(q["mode"]=="design" and all(type(q[k]) is int and q[k]==s[k]
           for k in ("in_mv","max_mv","out_mv","aux_mv")),"双路电压提案和原话不符")
    screen(s)
    return s


def design(turns,old):
    q,provider = propose(turns,prompt=PROMPT,contract_schema=schema())
    return q,provider,interpret(turns,q,old)
