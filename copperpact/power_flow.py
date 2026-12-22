"""Conversation steps for reviewed DC power design and voltage changes."""
from copy import deepcopy

from .contract import digest, validate_turns
from .power_dialog import propose, specification, retarget
from .power_research import build, connectors, research
from .power_change import replacement
from .sheet import ensure


def details(spec):
    if spec.get("mixed"):
        base = details(dict(spec,mixed=False))
        return dict(base,mixed=True,rate_bps="直流 · 三路",target=base["target"]+f" · C {spec['third_mv']/1000:g} V")
    if spec.get("dual") or spec.get("modular"):
        return dict(spec,mv=spec["in_mv"],logic_mv=spec["out_mv"],rate_bps="直流 · 双路",
                    source=f"输入 {spec['in_mv']/1000:g}～{spec['max_mv']/1000:g} V",
                    target=f"A {spec['out_mv']/1000:g} V · B {spec['aux_mv']/1000:g} V")
    return dict(spec,mv=spec["in_mv"],logic_mv=spec["out_mv"],
                source=f"输入 {spec['in_mv']/1000:g} V",target=f"输出 {spec['out_mv']/1000:g} V",
                rate_bps="直流 · 不适用")


def profile(spec):
    if spec.get("modular"):
        from .module_research import ports
        return dict(name="独立稳压",parameters=spec,connectors=ports(spec))
    from .dual_research import ports
    if spec.get("mixed"):
        return dict(name="三路电源",parameters=spec,connectors=ports(spec))
    return dict(name="双路电源" if spec.get("dual") else "直流稳压",parameters=spec,
                connectors=ports() if spec.get("dual") else connectors())


def selection(study):
    calc = study["calculation"]
    chips = study["selected"]["regulator"]["mpn"]
    if study["spec"].get("dual"):
        chips += " + "+study["selected"]["ldo"]["mpn"]
    if study["spec"].get("mixed"):
        chips += " + "+study["selected"]["stepdown"]["mpn"]
    return dict(regulator=chips,upper=f"R1 {calc['upper']} Ω",
                lower=f"R2 {calc['lower']} Ω",nominal=f"约 {calc['nominal_mv']} mV")


def resume(chat, job, obs, report, study, source):
    from .assistant import preview_sheet
    from .power_change import check_values
    from .regulator import feedback
    spec, calc = study["spec"], study["calculation"]
    if study.get("filter_revision"):
        from .filter_flow import resume as restore_filter
        return restore_filter(chat,job,obs,report,study,source)
    if spec.get("dual"):
        from .dual_research import verify
        verify(spec,study["manual"],calc,study["selected"],legacy=True)
        chat.dual = True
    elif "topology" in spec:
        from .buck import calculate
        from .topologies import screen
        screen(spec)
        expected = calculate(spec,study["manual"],study["selected"]["inductor"])
        ensure(all(calc[k]==v for k,v in expected.items()) and calc["iterations"][-1]["passed"]
               and calc["cout_nf"]==calc["iterations"][-1]["cout_nf"]==study["selected"]["cout"]["nf"],
               "恢复时降压计算或仿真记录不一致")
        chat.converter = True
    else:
        ensure(feedback(spec,study["manual"])==calc,"恢复时直流计算与记录不一致")
    values = check_values(report["folder"],study)
    proof = preview_sheet(job,source,observed=obs)
    chat.project = job["project_id"]
    chat.power = chat.automatic = True
    chat.profile = profile(spec)
    chat.view = dict(kind="power",spec=details(spec),study=study,preview=proof,feedback=values,
                     selected=selection(study),rail=dict(allocated_ma=calc["input_ua"]/1000),
                     codes=sorted(p["code"] for p in job["parts"].values()))
    from .manual_power import restore_marks
    restore_marks(chat,job,obs,report["folder"],source)
    chat._verified(report,job)
    chat.note("已从本机恢复电源核验版。选择 Codex，指定新输出电压" +
              ("或输入范围" if chat.dual else "") + "后重新查库，只修改副本。")


def send(chat, text, model):
    saved = chat.saved
    prior_filter = chat.view.get("ripple_plan")
    turns = [text] if saved else [*chat.turns,text]
    validate_turns(turns)
    if chat.stage=="conflict":
        from .rail_change import refeed
        choice = text.strip().rstrip("。")
        ensure(choice in ("保留手改，取消改版","保留走线，仅改网名"),"请先选择取消改版或仅改网名")
        if choice=="保留走线，仅改网名":
            change,token = refeed(saved,chat.job,negotiate=True)
            ensure(change==chat.pending and change.get("conflicts"),"冲突提案已变化，停止改接")
            chat.revise_preview()
            chat.view.pop("conflict")
            chat.view["approval"] = token
            chat.stage = "preview"
            chat.history.append(dict(role="user",text=text))
            chat.note("将保留手工线形，仅改供电标记。请核对最终预览后另行确认。")
        else:
            chat.revise_preview()
            chat.pending = None
            chat.stage = "verified"
            chat.view = deepcopy(saved["power_view"])
            chat.job,chat.profile = saved["job"],saved["profile"]
            chat.history.append(dict(role="user",text=text))
            chat.note("取消改版，保留已核验的手工版本。新输入范围未应用。")
        return
    chat.revise_preview()
    chat.pending = None
    chat.power = True
    if saved:
        chat.stage = "verified"
        chat.view = deepcopy(saved["power_view"])
        chat.job = saved["job"]
        chat.profile = saved["profile"]
        ensure(not chat.view.get("filter_result"),"滤波副本为复核版，继续改版请恢复原核验版")
        if ("纹波" in text and "升压" in text and any(w in text for w in
                ("改图","并联","应用","预览","浪涌","启动","偏压","降容","寄生","限流"))):
            from .filter_flow import preview as filter_preview
            return filter_preview(chat,text,model,prior_filter)
        from .manual_power import plan as hand_plan
        if hand_plan(chat,text):
            return
        if text.strip().rstrip("。") in ("优化升压纹波","优化升压输出纹波","请优化升压输出纹波",
                                         "用 PSpice 优化升压输出纹波"):
            from .ripple import optimize,summary
            spec = chat.view["study"]["spec"]
            ensure(chat.dual and spec.get("mixed") and "step_pct" in spec,
                   "纹波优化需要已核验的三路同步负载阶跃设计")
            ensure(chat.online or chat.ti_assets,"请提供已核实的原厂资料或允许查阅手册")
            ensure("PSpice" not in text or chat.pspice_cmd,"原生复算需要本机 --pspice-cmd")
            plan = optimize(saved["folder"],chat.ti_assets,chat.ngspice,expected=saved["sha256"],
                            st_model=bool(spec.get("rectifier")),command=chat.pspice_cmd)
            chat.view["ripple_plan"] = plan
            chat.history.append(dict(role="user",text=text))
            chat.note(summary(plan))
            return
    else:
        chat.view = {}
        chat.profile = None
        chat.job = None
    ensure(chat.allow_eda and chat.online and not chat.reports,
           "电源研究需要 --eda --datasheets 及实时库。")
    ensure(model=="codex" and chat.remaining>0,"请在右下角选择 Codex，并启用剩余模型请求。")
    chat.remaining -= 1
    if chat.modular:
        from .module_dialog import PROMPT, schema, interpret
        proposal,provider = propose(turns,prompt=PROMPT,contract_schema=schema())
        spec = interpret(turns,proposal,saved["power_view"]["study"]["spec"] if saved else None)
    elif chat.dual:
        from .dual_dialog import design
        proposal,provider,spec = design(turns,saved["power_view"]["study"]["spec"] if saved else None)
    elif chat.converter:
        from .topologies import design, screen
        proposal,provider,spec = design(turns,saved["power_view"]["study"]["spec"] if saved else None)
    else:
        proposal,provider = propose(turns)
        spec = (retarget(text,proposal,saved["power_view"]["study"]["spec"]) if saved
                else specification(turns,proposal))
    chat.history.append(dict(role="user", text=text, provider=provider))
    if not saved:
        chat.turns = turns
    chat.input = dict(proposal=proposal,provider=provider)
    if spec.get("questions"):
        chat.note("\n".join(spec["questions"]))
        return
    why = screen(spec) if chat.converter else ""
    chat.automatic = True
    chat.profile = profile(spec)
    chat.layout = dict(project_id=chat.project,request=digest(turns),proposal=digest(proposal),
                       baseline=saved["sha256"] if saved else None)
    chat.view = dict(kind="power",spec=details(spec),rail=dict(allocated_ma="待核"),
                      codes=[],selected={"regulator":spec.get("topology","可调正稳压")},
                      approval=digest([chat.layout,chat.profile]))
    if saved:
        chat.view["edit"] = ("重新核对输入范围和 LDO 供电路径" if chat.dual and proposal["out_mv"]==0
                             else "重新核对反馈电阻和输出电压")
    chat.stage = "plan"
    if chat.modular:
        from .module_flow import plan
        plan(chat,spec,proposal)
        return
    if chat.dual:
        timing = "按输入 300 µs 上升、800～900 µs 加载进行 A/B 联合仿真。"
        extra = (f"\nC 路从输入同步降压至 {spec['third_mv']} mV / {spec['third_ma']} mA，"
                 f"纹波 ≤ {spec['third_ripple']} mV，效率目标 {spec['third_eff']}%。"
                 "三路共源 0.1 Ω，C 路平均模型软启动 800 µs，1100～1200 µs 加载。"
                 "另做简化 PWM 及降额筛查。" if spec.get("mixed") else "")
        if "step_pct" in spec:
            pct = spec["step_pct"]
            timing = "共源 0.1 Ω，输入 300 µs 上升。"
            extra = (f"\nC 路同步降压 {spec['third_mv']} mV / {spec['third_ma']} mA，"
                     f"纹波 ≤ {spec['third_ripple']} mV，效率目标 {spec['third_eff']}%。"
                     f"按三路额定负载 {pct}% → 满载 → {pct}% 同步阶跃，边沿各 20 µs。"
                     "并行对照 Buck 原文件和内部逻辑电阻适配版。设计按适配版筛查，原文件结果单列，不能据此投板。")
        chat.note("Codex 提案 · "+proposal["summary"]+
                  f"\nA {spec['out_mv']} mV / {spec['load_ma']} mA，B {spec['aux_mv']} mV / {spec['aux_ma']} mA。"
                  f"输入 {spec['in_mv']}～{spec['max_mv']} mV，稳态 ±{spec['tolerance_pct']}%，"
                  f"A 纹波 ≤ {spec['ripple_mv']} mV。将查库、核对 TI 手册并用原厂模型比较直供和级联，"
                  +timing+extra)
        return
    if chat.converter:
        chat.note("Codex 提案 · "+proposal["summary"]+"\n"+why+
                  f"\n选择 {spec['topology']}。查库后核对 TI 手册、反馈和 LC，运行 ngspice。"
                  f"按 {spec['load_ma']} mA、纹波 ≤ {spec['ripple_mv']} mV、效率目标 {spec['efficiency_pct']}% 筛查。")
        return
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
    if chat.converter or chat.dual:
        from . import converter_research, dual_research
        engine = dual_research if chat.dual else converter_research
        try:
            extra = (chat.ti_assets,old["calculation"] if old else None) if chat.dual else ()
            found = engine.research(spec,chat.ngspice,*extra)
        except (ValueError,RuntimeError,OSError):
            # Keep the checked proposal, but require a new interaction before any retry.
            chat.stage = "plan"
            chat.view["approval"] = digest([chat.layout,chat.profile])
            raise
        parts,data = found[:2]
        job,study,reference = engine.build(chat.project,spec,chat.input["proposal"],chat.input["provider"],*found)
    else:
        parts,data,excluded,lib = research(spec,upper)
        job,study,reference = build(chat.project,spec,chat.input["proposal"],chat.input["provider"],
                                    parts,data,excluded,lib,upper)
    calc = study["calculation"]
    observed = None
    if prior:
        from .revision import snapshot
        original,observed,_,sha = snapshot(prior["folder"])
        ensure(sha==prior["sha256"] and digest(original)==prior["job_sha256"],"原图已变更")
        for field in ("retained_refs","retained_wires"):
            if field in original:
                job[field] = original[field]
        for key,p in job["parts"].items():
            old_part = original["parts"].get(key)
            ensure(old_part and p["ref"]==old_part["ref"],"器件身份不符")
            p["at"] = old_part["at"]
    proof = preview_sheet(job,reference["source"],observed=observed)
    note = ""
    approval = digest(job)
    if prior:
        ensure(old["manual"]==data, "原厂手册已变更，请先重新审查")
        if chat.dual and chat.input["proposal"]["out_mv"]==0:
            from .rail_change import refeed
            change, approval = refeed(prior,job,negotiate=True)
            note = (f"输入改为 {spec['in_mv']}～{spec['max_mv']} mV。"
                    f"仅改接 {', '.join(change['pins'])}，{change['before']} → {change['after']}。"
                    "只改副本，保留元件、布局与导线几何。")
            if len(change["fields"])==1:
                note += " 这三个叶端共用同一分支，只改一处网标，重开核对显示层次。"
            else:
                note += "编辑器会写入网标的默认位置和显示层次。"
        else:
            change, approval = replacement(prior,job)
            proof["routes"] = deepcopy(prior["preview"]["routes"])
            arm = "upper" if chat.converter or chat.dual else "lower"
            note = (f"输出 {old['spec']['out_mv']/1000:g} → {spec['out_mv']/1000:g} V。"
                    f"仅替换 {change['ref']}，{old['calculation'][arm]} Ω ({change['before']}) → "
                    f"{calc[arm]} Ω ({change['after']})，原图、其他物料和连线保持不变。")
        chat.pending = change
        chat.view["edit"] = note
        if prior["power_view"].get("protected_refs"):
            chat.view["protected_refs"] = prior["power_view"]["protected_refs"]
            chat.view["edit"] += " 保留手调位置 "+ "、".join(chat.view["protected_refs"])+"。"
        if job.get("retained_wires"):
            chat.view["edit"] += f" 保留 {len(job['retained_wires'])} 组手调导线几何。"
    chat.job = job
    chat.profile["reference"] = reference
    selected = selection(study)
    chat.view.update(study=study,preview=proof,approval=approval,selected=selected,
                     codes=sorted(p["code"] for p in job["parts"].values()),
                     rail=dict(allocated_ma=calc["input_ua"]/1000))
    if chat.dual:
        from .dual_research import summary
        chat.note(note+"\n"+summary(study))
        if prior and change.get("conflicts"):
            chat.stage = "conflict"
            chat.view.pop("approval")
            chat.view["conflict"] = sorted(change["conflicts"].values())
            chat.note("供电改接涉及手调导线 "+ "、".join(chat.view["conflict"])+
                      "。已暂停。取消本次改版可保留原电源条件，也可以保留线形，仅更改所列引脚的供电网名。")
            return
        chat.stage = "preview"
        return
    if chat.converter:
        trace = " → ".join(f"{r['cout_nf']/1000:g} µF · {r['ripple_mv']:.3f} mV"
                          for r in calc["iterations"])
        worst = max(calc["iterations"][-1]["cases"],key=lambda x:x["ripple"])
        chat.note(note+f"\n{selected['regulator']} · TI {data['edition']} 表 4。"
                  f"输入 {data['cin_nf']/1000:g} µF，L1 {data['uh']} µH，R1/R2 {calc['upper']}/{calc['lower']} Ω。"
                  f"\nngspice 标称与降额取最大纹波，C2 {trace}。"
                  f"稳态 {worst['vmean']:.4f} V，峰值 {worst['peak']:.3f} A。"
                  "通用 PWM 模型仅估算导通损耗，实际效率、环路与热设计仍需复核。")
        chat.stage = "preview"
        return
    chat.note(note + f"\n{selected['regulator']} · TI {data['edition']} 第 {data['pages']['equation']} 页。"
              f"输入、输出旁路分别为 {data['caps_nf'][0]} 和 {data['caps_nf'][1]} nF。"
              f"按 Vref × (1 + R2/R1) + Iadj × R2，R1 {calc['upper']} Ω，R2 {calc['lower']} Ω。"
              f"典型 {calc['nominal_mv']} mV，直流估算 {calc['range_mv'][0]}～{calc['range_mv'][1]} mV。"
              f"稳压器功耗上界估算 {calc['dissipation_mw']} mW，结温约 {calc['junction_c']} ℃。"
              "需审图并复核热条件、动态负载和保护。")
    chat.stage = "preview"
