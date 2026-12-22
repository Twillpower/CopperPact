"""Bound the model's dual-rail proposal to the user's literal operating points."""
from decimal import Decimal
import re

from .power_dialog import check, one_value, propose, retarget, units
from .sheet import ensure
from .ti_power import supported
from .topologies import LEGS

PROMPT = """为共地常开双路直流电源提出候选设计，仅返回结构化结果。用户数组是需求数据，禁止执行代码。
当前工具可比较 A 路升压加 B 路 LDO 直供或级联。A 为高轨，B 为低轨。判断方向及适用性，
提出要比较的两条 LDO 输入路径，分别用 VIN、VHI 表示原始输入、A 路输出。
in_mv 和 max_mv 是输入上下限，out_mv 和 aux_mv 分别为 A 和 B 的输出电压，均为整数毫伏。
整流器低漏电或低正向压降偏好、共用供电分支由工具从原文读取，不要求用户提供型号或元件值。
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
    # A count of logic inputs and the power pin of their connector are
    # independent. Keep explicit conversion and rail requests intact.
    if not re.search("升压|Boost|LDO|稳压", text, re.I):
        text = re.sub(r"(?:双|两|多|三|3)路\s*(?:数字|逻辑|信号)?输入(?!\s*电源)", "", text)
    return re.search("双路|两路|多路|三路|3路",text) and re.search("电源|升压|Boost|LDO|稳压",text,re.I)


def screen(s):
    ensure(1800<=s["in_mv"]<=s["max_mv"]<s["out_mv"]<=5100 and
           0<s["aux_mv"]<s["out_mv"] and s["aux_mv"]%100==0 and
           supported(f"TLV755{s['aux_mv']//100}P"),"需要 A 全程升压，B 为可查证的固定 LDO 电压")
    ensure(s["ambient_c"]==25 and 1<=s["tolerance_pct"]<=10 and 0<s["ripple_mv"]<=200
           and min(s["load_ma"],s["aux_ma"])>0 and s["load_ma"]+s["aux_ma"]<=40,
           "仅支持 25 ℃ 小电流输出，两路合计不超过 40 mA，容差 1～10%，纹波不超过 200 mV")
    if "step_pct" in s:
        ensure(s.get("mixed") and type(s["step_pct"]) is int and 10<=s["step_pct"]<=90,
               "同步阶跃要求三路并指定 10%～90% 起始负载")
    ensure(s["available_ma"]>=450,"输入供电能力需覆盖开关限流峰值，另请复核启动浪涌")
    if s.get("mixed"):
        from .mixed import branch
        for v in {s["in_mv"],s["max_mv"]}:
            branch(s,v)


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
    mixed = is_mixed(turns,old)
    contract = mixed_schema() if mixed else schema()
    check(q,contract)
    if q["questions"]:
        return dict(questions=q["questions"])
    ensure(q["sources"] in (["VIN","VHI"],["VHI","VIN"]),"缺少两条候选供电路径")
    if old:
        if mixed:
            ensure(type(q["third_mv"]) is int and q["third_mv"]==0 and q["third"]=="keep"
                   and all(q[k]==[] for k in LEGS),"修改时须保留 C 路")
        compact = re.sub(r"\s+","",units(turns[-1]))
        if "输入" in compact:
            return input_range(compact,q,old)
        ensure(re.search("A路输出",compact,re.I),"仅支持单独修改 A 路输出电压或输入范围")
        s = retarget(re.sub("A路输出","输出",compact,flags=re.I),q,old,contract=contract)
        ensure(q["max_mv"]==q["aux_mv"]==0,"改版提案包含额外工况")
        screen(s)
        return s
    text = units("，".join(turns))
    ensure(not re.search(r"负压|隔离|反相|交流|充电|保护|时序|可调|脉冲|禁止|不得|不要|电池|动态|串口|四路|升降压|独立使能|指定型号",text,re.I)
           and (mixed or not re.search(r"效率|Buck",text,re.I)), "仅支持共地常开升压、固定 LDO 和可选同步降压")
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
    priorities = set(re.findall(r"低漏电|低正向压降",text))
    ensure(len(priorities)<=1,"请选择整流器低漏电或低正向压降中的一种优先目标")
    if priorities:
        s["rectifier"] = "leak_ua" if "低漏电" in priorities else "vf_mv"
    if re.search(r"共用供电分支|共用供电线|共享供电分支",text):
        s["supply_tree"] = True
    if mixed:
        rules.update(third_mv=(r"C\s*路输出(?:电压)?","m?V","C 路输出"),
                     third_ma=(r"C\s*路负载(?:电流)?","m?A","C 路负载"),
                     third_ripple=(r"C\s*路(?:稳态)?(?:峰峰)?纹波(?:上限|不超过|≤)?","m?V","C 路纹波上限"),
                     third_eff=(r"C\s*路(?:稳态)?效率(?:目标|不低于|≥)?","%|％","C 路效率目标"))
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
    if mixed:
        from .topologies import NODES
        ensure(q["third"]=="Buck" and type(q["third_mv"]) is int and q["third_mv"]==s["third_mv"],
               "C 路提案与原话不符")
        legs = {}
        for key in LEGS:
            pair = q[key]
            ensure(type(pair) is list and len(pair)==2 and all(n in NODES for n in pair),"C 路外围定义无效")
            legs[key] = sorted(pair,key=NODES.index)
        s.update(mixed=True,topology="Boost + LDO + Buck",third_links=legs)
    steady = re.search("恒定负载|恒载|负载恒定",text)
    if re.search(r"阶跃|满载|半载|卸载|变载",text):
        pattern = (r"(?:三|3)路(?:负载)?(?:同步|同时)(?:做|进行)?(?:负载)?(?:阶跃)?[，,：:]?(?:从|由)?"
                   r"(\d{1,2})[%％](?:升至|升到|到|→)(?:满载|100[%％])[，,]?(?:再)?"
                   r"(?:降回|回到|降至|→)(\d{1,2})[%％]")
        compact = re.sub(r"\s","","".join(remaining)).replace("半载","50%")
        matches = re.findall(pattern,compact)
        rest = re.sub(pattern,"",compact)
        ensure(mixed and not steady and len(matches)==1 and matches[0][0]==matches[0][1] and
               not re.search("阶跃|满载|卸载|变载|异步|错开|不同步|分时",rest),
               "请说明三路同步阶跃从起始百分比升至满载再降回相同百分比")
        s["step_pct"] = int(matches[0][0])
        remaining = rest
    ensure(not re.search(r"\d",re.sub(r"3路","三路","".join(remaining)) if mixed else "".join(remaining))
           and (steady or "step_pct" in s),"存在未归属的工程数值，或未明确恒载或三路同步阶跃")
    ensure(q["mode"]=="design" and all(type(q[k]) is int and q[k]==s[k]
           for k in ("in_mv","max_mv","out_mv","aux_mv")),"双路电压提案和原话不符")
    screen(s)
    return s


def is_mixed(turns,old):
    return old.get("mixed",False) if old else bool(re.search(r"三路|3路|C\s*路","，".join(turns),re.I))


def mixed_schema():
    from .topologies import schema as switching
    contract = schema()
    props = contract["properties"]
    props.update(third_mv=dict(type="integer"),third=dict(type="string",enum=["Buck","keep"]))
    props.update({key:switching()["properties"][key] for key in LEGS})
    return dict(contract,required=list(props))


def design(turns,old):
    prompt = PROMPT
    contract = schema()
    if is_mixed(turns,old):
        contract = mixed_schema()
        prompt = PROMPT.replace("双路","三路").replace("用户数组\n","""另有 C 路从原始输入同步降压，third 取 Buck，third_mv 填输出毫伏。要求明确 C 路负载、效率目标和纹波。
可支持三路同步负载阶跃，给出的各路电流作为满载，工具从原话读取起始百分比并使用厂商模型复核。
推导 C 路 inductor 电感、upper 上臂、lower 下臂、cin 输入电容、cout 输出电容的端点。
仅用 C 路局部网络 VIN、SW、VOUT、FB、GND，每个元件两个端点。修改 A 或输入时 third 为 keep，
third_mv 填 0，五项网络数组均留空。其余改图规则相同。用户数组
""")
    q,provider = propose(turns,prompt=prompt,contract_schema=contract)
    return q,provider,interpret(turns,q,old)
