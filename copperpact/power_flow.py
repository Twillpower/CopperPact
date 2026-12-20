"""Conversation steps for reviewed DC power design and voltage changes."""
from copy import deepcopy

from .contract import digest, validate_turns
from .power_dialog import propose, specification, retarget
from .power_research import build, connectors, research
from .power_change import replacement
from .sheet import ensure


def details(spec):
    return dict(spec,mv=spec["in_mv"],logic_mv=spec["out_mv"],
                source=f"输入 {spec['in_mv']/1000:g} V",target=f"输出 {spec['out_mv']/1000:g} V",
                rate_bps="直流 · 不适用")


def selection(study):
    calc = study["calculation"]
    return dict(regulator=study["selected"]["regulator"]["mpn"],upper=f"R1 {calc['upper']} Ω",
                lower=f"R2 {calc['lower']} Ω",nominal=f"约 {calc['nominal_mv']} mV")


def resume(chat, job, obs, report, study, source):
    from .assistant import preview_sheet
    from .power_change import check_values
    from .regulator import feedback
    spec, calc = study["spec"], study["calculation"]
    ensure(feedback(spec,study["manual"])==calc,"恢复时直流计算与记录不一致")
    values = check_values(report["folder"],study)
    proof = preview_sheet(job,source,observed=obs)
    chat.project = job["project_id"]
    chat.power = chat.automatic = True
    chat.profile = dict(name="直流稳压",parameters=spec,connectors=connectors())
    chat.view = dict(kind="power",spec=details(spec),study=study,preview=proof,feedback=values,
                     selected=selection(study),rail=dict(allocated_ma=calc["input_ua"]/1000),
                     codes=sorted(p["code"] for p in job["parts"].values()))
    chat._verified(report,job)
    chat.note("已从本机恢复电源核验版。选择 Codex，指定新输出电压后重新查库，只修改副本。")


def send(chat, text, model):
    saved = chat.saved
    turns = [text] if saved else [*chat.turns,text]
    validate_turns(turns)
    chat.revise_preview()
    chat.pending = None
    chat.power = True
    if saved:
        chat.stage = "verified"
        chat.view = deepcopy(saved["power_view"])
        chat.job = saved["job"]
        chat.profile = saved["profile"]
    else:
        chat.view = {}
        chat.profile = None
        chat.job = None
    ensure(chat.allow_eda and chat.online and not chat.reports,
           "电源研究需要 --eda --datasheets 及实时库。")
    ensure(model=="codex" and chat.remaining>0,"请在右下角选择 Codex，并启用剩余模型请求。")
    chat.remaining -= 1
    proposal, provider = propose(turns)
    chat.history.append(dict(role="user", text=text, provider=provider))
    if saved:
        spec = retarget(text,proposal,saved["power_view"]["study"]["spec"])
    else:
        spec = specification(turns,proposal)
        chat.turns = turns
    chat.input = dict(proposal=proposal,provider=provider)
    if spec.get("questions"):
        chat.note("\n".join(spec["questions"]))
        return
    chat.automatic = True
    chat.profile = dict(name="直流稳压",parameters=spec,connectors=connectors())
    chat.layout = dict(project_id=chat.project,request=digest(turns),proposal=digest(proposal),
                       baseline=saved["sha256"] if saved else None)
    chat.view = dict(kind="power",spec=details(spec),rail=dict(allocated_ma="待核"),
                      codes=[],selected={"regulator":"可调正稳压"},approval=digest([chat.layout,chat.profile]))
    if saved:
        chat.view["edit"] = "重新核对反馈电阻和输出电压"
    chat.stage = "plan"
    chat.note("Codex 提案 · " + proposal["summary"] +
              f"\n按最大负载 {spec['load_ma']} mA、环境 {spec['ambient_c']} ℃、输出 ±{spec['tolerance_pct']}% 复核。"
              "允许查库后将检索 TI 手册、计算反馈网络并核对库符号。")


def preview(chat):
    from .assistant import preview_sheet
    chat.revise_preview()
    prior = chat.saved
    old = prior["power_view"]["study"] if prior else None
    upper = old["calculation"]["upper"] if old else None
    spec = chat.profile["parameters"]
    parts,data,excluded,lib = research(spec,upper)
    job,study,reference = build(chat.project,spec,chat.input["proposal"],chat.input["provider"],
                                parts,data,excluded,lib,upper)
    calc = study["calculation"]
    proof = preview_sheet(job,reference["source"])
    note = ""
    approval = digest(job)
    if prior:
        ensure(old["manual"]==data, "原厂手册已变更，请先重新审查")
        change, approval = replacement(prior,job)
        proof["routes"] = deepcopy(prior["preview"]["routes"])
        chat.pending = change
        note = (f"输出 {old['spec']['out_mv']/1000:g} → {spec['out_mv']/1000:g} V。"
                f"仅替换 {change['ref']}，{old['calculation']['lower']} Ω ({change['before']}) → "
                f"{calc['lower']} Ω ({change['after']})，原图、其他物料和连线保持不变。")
        chat.view["edit"] = note
    chat.job = job
    chat.profile["reference"] = reference
    selected = selection(study)
    chat.view.update(study=study,preview=proof,approval=approval,selected=selected,
                     codes=sorted(p["code"] for p in job["parts"].values()),
                     rail=dict(allocated_ma=calc["input_ua"]/1000))
    chat.note(note + f"\n{selected['regulator']} · TI {data['edition']} 第 {data['pages']['equation']} 页。"
              f"输入、输出旁路分别为 {data['caps_nf'][0]} 和 {data['caps_nf'][1]} nF。"
              f"按 Vref × (1 + R2/R1) + Iadj × R2，R1 {calc['upper']} Ω，R2 {calc['lower']} Ω。"
              f"典型 {calc['nominal_mv']} mV，直流估算 {calc['range_mv'][0]}～{calc['range_mv'][1]} mV。"
              f"稳压器功耗上界估算 {calc['dissipation_mw']} mW，结温约 {calc['junction_c']} ℃。"
              "需审图并复核热条件、动态负载和保护。")
    chat.stage = "preview"
