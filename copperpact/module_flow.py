"""Planning and independent readback for module changes."""
from copy import deepcopy
from hashlib import sha256

from . import module_research, module_sheet, rail_spice
from .contract import digest
from .module_dialog import OPTIONS, screen
from .power_flow import details, profile
from .sheet import ensure


def plan(chat,s,q):
    selected = [OPTIONS[k] for k in s["modules"]]
    chat.view["selected"] = dict(regulator="双 LDO · "+("、".join(selected) or "上拉使能"))
    change = ""
    if chat.saved:
        change = ("增加" if q["add"] else "删除")+"、".join(OPTIONS[k] for k in q["add"]+q["remove"])
        chat.view["edit"] = change
    chat.note("Codex 提案 · "+q["summary"]+"\n"+change+
              f"\n输入 {s['in_mv']}～{s['max_mv']} mV，共用上拉使能。"
              f"A {s['out_mv']} mV / {s['load_ma']} mA，B {s['aux_mv']} mV / {s['aux_ma']} mA。"
              f"阻性负载，稳态 ±{s['tolerance_pct']}%，环境 {s['ambient_c']} ℃。"
              "将比较在产料号、手册和原厂瞬态模型。"+
              ("输入欠压约 2.93 V 时两路关断。" if "uv" in s["modules"] else "")+
              ("外部仅允许开漏拉低关断。" if "enable" in s["modules"] else "")+
              ("红灯指示 A 路带电，不代表电压合格。" if "led" in s["modules"] else ""))


def verify(job,study):
    s,data = study["spec"],study["manual"]
    trial = deepcopy(s)
    screen(trial)
    ensure(trial==s,"限流参数变化")
    expected = {}
    for key,ref,role,links in module_sheet.components(s):
        code = module_research.ports(s)[0]["code"] if role=="port" else study["selected"][role]["code"]
        expected[key] = [ref,code]
    ensure(expected=={k:[p["ref"],p["code"]] for k,p in job["parts"].items()},"模块与选型不符")
    runs = study["calculation"]["runs"]
    ensure([r["vin"] for r in runs]==sorted({s["in_mv"]/1000,s["max_mv"]/1000}),"缺输入端点")
    for r in runs:
        text,keys = rail_spice.deck(s,data,r["vin"])
        ensure(text==r["deck"] and sha256(text.encode("ascii")).hexdigest()==r["sha256"] and
               r["step_us"]==10 and set(keys)==set(r["values"]),"仿真数据与电路不符")
        rail_spice.validate(s,data,r["values"])


def result(job,study,proof):
    s = study["spec"]
    parts = study["selected"]
    return dict(kind="power",spec=details(s),study=study,preview=proof,
                selected={k:parts[k]["mpn"] for k in ("a","b","uv") if k in parts},
                rail=dict(allocated_ma=round(max(-r["values"]["peak"]*1000
                            for r in study["calculation"]["runs"]),2)),
                codes=sorted({p["code"] for p in job["parts"].values()}))


def preview(chat):
    from .assistant import preview_sheet
    from .module_change import apply
    chat.revise_preview()
    s = deepcopy(chat.profile["parameters"])
    chat.stage = "plan"
    chat.view["approval"] = digest([chat.layout,chat.profile])
    found = module_research.research(s,chat.ngspice,chat.ti_assets)
    ensure(s==chat.profile["parameters"],"研究条件发生变化")
    job,study,ref = module_sheet.build(chat.project,s,chat.input["proposal"],chat.input["provider"],*found)
    verify(job,study)
    proof = preview_sheet(job,ref["source"])
    view = result(job,study,proof)
    note = "新建独立工程"
    if chat.saved:
        change,token = apply(chat.saved,job)
        note = chat.view["edit"]+" · "+"、".join(change["refs"])+"，原件和其余图元保留"
        chat.pending = change
        view["edit"] = note
    else:
        token = digest(job)
    chat.job = job
    chat.profile["reference"] = ref
    chat.view = dict(view,approval=token)
    chat.note(note+"。"+" + ".join(view["selected"].values())+
              f"。共 {len(job['parts'])} 件，{proof['pin_count']} 脚。"
              f"ngspice 标称瞬态通过，输入峰值 {view['rail']['allocated_ma']} mA。"+
              ("欠压关断及恢复通过，监控器内部开关做了兼容转换。" if "uv" in s["modules"] else "")+
              ("外部拉低关断和释放通过。" if "enable" in s["modules"] else "")+
              (f"A 路指示串 {s['ohms']} Ω，LED 为近似模型。" if "led" in s["modules"] else "")+
              "需人工复核温升、器差、热插拔和启动。")
    chat.stage = "preview"


def resume(chat,job,obs,report,study,source):
    from .assistant import preview_sheet
    verify(job,study)
    proof = preview_sheet(job,source,observed=obs)
    chat.project = job["project_id"]
    chat.power = chat.automatic = chat.modular = True
    chat.profile = profile(study["spec"])
    chat.view = result(job,study,proof)
    chat._verified(report,job)
    chat.note("已恢复独立稳压核验版。可增删欠压保护、外部使能或状态指示灯。")
