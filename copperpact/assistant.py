"""Single-project conversation. Planning, independent review and execution stay separate."""

from collections import Counter
from copy import deepcopy
import re
import secrets

from .contract import digest, fields, string, validate_turns
from .intent import request
from .planning import REQUIRED, plan
from .sheet import design_check, ensure, prepare


def constraints(data):
    fields(data, ("schema", "name", "parameters", "connectors", "reference"))
    ensure(data["schema"] == "copperpact.constraints.v1", "需要 constraints.v1 工程约束")
    string(data["name"], 50)
    ensure(isinstance(data["parameters"], dict), "需要工程参数")
    ensure(REQUIRED <= data["parameters"].keys(), "请补全电源、分配和资源参数")
    ports = data["connectors"]
    ensure(type(ports) is list and 0 < len(ports) <= 16, "请列出端子及逐脚端口")
    for row in ports:
        fields(row, ("code", "ports"))
        string(row["code"], 12)
        ensure(re.fullmatch(r"C[1-9][0-9]{0,11}", row["code"]), "端子商城编号不正确")
        ensure(type(row["ports"]) is list and 0 < len(row["ports"]) <= 12, "需要端口列表")
        for port in row["ports"]:
            string(port, 80)
    ref = data["reference"]
    fields(ref, ("source", "pins"))
    string(ref["source"])
    ensure(type(ref["pins"]) is dict and ref["pins"], "需要独立逐脚表")
    return deepcopy(data)


def assemble(result, connectors):
    """Group by actual module ownership and put each bypass near its owner."""
    circuit = result["circuit"]
    placement, boundary, rows = {}, {}, {}
    counts = Counter()
    for key, dev in circuit["devices"].items():
        passive = dev["near"] is not None
        prefix = "C" if passive else "U"
        counts[prefix] += 1
        placement[key] = prefix + str(counts[prefix])
        group = rows.setdefault(dev["module"], [[], []])
        group[int(passive)].append(key)
    owners = {k: dev["module"] for k, dev in circuit["devices"].items()}
    port_owners = {}
    for endpoints in circuit["nets"].values():
        modules = {owners[p.rsplit(".", 1)[0]] for p in endpoints if p.rsplit(".", 1)[0] in owners}
        for p in endpoints:
            port_owners[p] = modules
    for i, connector in enumerate(connectors, 1):
        key = "terminal" + str(i)
        ports = connector["ports"]
        boundary[key] = ["J" + str(i), connector["code"], ports]
        group = max(rows, key=lambda m: sum(m in port_owners.get(p, ()) for p in ports))
        inbound = any(p.startswith("in.") for p in ports)
        main = rows[group][0]
        main.insert(0 if inbound else len(main), key)
    sections = []
    for module, (main, bypass) in rows.items():
        sections.append([module, [row for row in (main, bypass) if row]])
    layout = dict(sections=sections, rails={"POWER": "Power", "GROUND": "AnalogGround"})
    return dict(schema="copperpact.layout.v2", planning=result["input"], placement=placement,
                boundary=boundary, layout=layout)


def binding_table(result, layout):
    """Use the catalog, not connectivity assertions, to bind the selected ICs."""
    parts = {}
    for dev in result["circuit"]["devices"].values():
        part = dev["part"]
        parts[part["code"]] = dict(name=part["mpn"], device=part["library"]["device"],
                                   footprint=part["library"]["footprint"],
                                   roles=[pin["role"] for pin in dev["pins"].values()])
    # A connector's physical identity must come from a checked library report.
    for _, code, ports in layout["boundary"].values():
        ensure(code not in parts or parts[code].get("terminal_count") == len(ports),
               "端子与其他器件冲突或引脚数不一致")
        parts[code] = dict(terminal_count=len(ports))
    return parts


def compile_sheet(result, layout, reference, reports):
    from .library import complete, symbol_shapes

    parts = binding_table(result, layout)
    for report in reports:
        for row in report["rows"]:
            code = row["code"]
            n = parts.get(code, {}).get("terminal_count")
            if n:
                ensure(complete(row) and len(row["pins"]) == n, "端子引脚数或封装不符 " + code)
                labels = dict(row["pins"])
                ensure(set(labels) == {str(i) for i in range(1, n+1)}, "端子脚号不连续")
                parts[code] = dict(name=row["name"], device=row["device"], footprint=row["footprint"],
                                   roles=[labels[str(i)] for i in range(1, n+1)])
    library = dict(schema="copperpact.bindings.v1", source=digest(reports), parts=parts)
    shapes = symbol_shapes(reports, library)
    ensure(shapes.keys() == parts.keys(), "缺少实测符号 " + ", ".join(sorted(parts.keys()-shapes.keys())))
    expected = dict(schema="copperpact.expected.v1", project_id=result["project_id"], **reference)
    job = prepare(layout, expected, library, shapes=shapes)
    errors = design_check(job)
    if errors:
        bad = errors[0]
        raise ValueError(f"独立预期有 {len(errors)} 处不符，首项 {bad['ref']}，脚号 {bad.get('pin', '料号')}")
    return job, preview_sheet(job, reference["source"])


def preview_sheet(job, source, *, observed=None):
    from .routing import preview_routes
    from .placement import bounds, pins_at
    from .chat_revision import segments
    shapes = job["page"]["shapes"]
    routes = (preview_routes(job) if observed is None else
              segments({w["id"]:w["line"] for w in observed["wires"]}))
    items = []
    for part in job["parts"].values():
        shape = shapes[part["code"]]
        items.append(dict(ref=part["ref"], code=part["code"], name=part["binding"]["name"],
                          pins=part["pins"], roles=part["binding"]["roles"], at=part["at"],
                          box=list(bounds(part, shape)), contacts=list(pins_at(part, shape))))
    return dict(parts=items, frames=job["page"]["frames"], routes=routes,
                pin_count=sum(len(p["pins"]) for p in items), source=source)


def _questions(result):
    """Fold only equivalent, standalone prompts. Preserve multi-part questions and the source plan."""
    missing = "请补充 " + ", ".join(sorted(REQUIRED))
    prompts = {
        "请确认 supply": "由哪个端口或电源供电？",
        "请确认 direction": "收发方向如何控制？",
        "请确认 duplex": "总线使用哪种双工方式？",
        "请确认 termination": "终端电阻如何配置？",
    }
    questions = {}
    for question in result["questions"]:
        if question == missing:
            continue
        question = prompts.get(question, question)
        key = re.sub(r"\s+", "", question).rstrip("？?")
        if re.fullmatch(r"(?:需要支持的)?(?:最高)?(?:通信|串行)?(?:速率|波特率)(?:为|是)?多少", key):
            key = "最高通信速率"
        elif re.fullmatch(r"(?:总线|RS-?485端?)?(?:采用|使用|是)?两线半双工还是四线全双工", key, re.I):
            key = "总线双工方式"
        questions.setdefault(key, question)
    return list(questions.values())


def _blockers(result):
    reasons = {
        "ambiguous_or_unknown_conversion": "请说明从哪种接口转换到哪种接口。",
        "existing_project": "此入口只支持新建独立图页。",
        "conversion": "暂不支持这个转换方向。",
        "supply_voltage_mismatch": "口述电压与工程约束不符，请核对供电电压。",
        "single_domain": "当前模块要求供电和逻辑电压相同。",
        "supply": "供电来源与所选模块不符。",
        "direction": "请核对模块的收发方向控制方式。",
        "data_isolation": "缺少经验证的信号隔离模块。",
        "isolated_power": "缺少经验证的隔离电源。",
        "current_budget": "分配的电流超过可用电流。",
        "allocations": "请为选中的每个模块单独分配电流。",
        "exclusive_pins": "多个信号重复占用同一引脚。",
        "resources": "请核对输入端所需的引脚资源。",
        "additional_io": "额外的输入输出超出当前接口模块范围。",
        "unsupported_termination": "当前仅支持外部终端电阻，请说明终端的具体安排。",
        "unsupported_duplex": "暂时只支持两线半双工。",
        "unsupported_supply": "请说明是 USB 供电还是外部供电。",
        "unsupported_direction": "请说明是自动方向控制还是硬件方向控制。",
    }
    issues = [c["reason"] for c in result["conflicts"]]
    issues.extend(reasons.get(key, key) for key in result["gaps"])
    return "暂不能生成。\n" + "\n".join(issues)


class Conversation:
    """Caller serializes access. Each accepted operation invalidates earlier confirmations."""

    def __init__(self, *, profile=None, reports=(), allow_eda=False, model_calls=0, online=False,
                 ngspice=None, ti_assets=None, foreground=False, integrated=True, pspice_cmd=None):
        self.foreground = foreground
        self.integrated = foreground and integrated
        self.ti_assets = ti_assets
        self.ngspice = ngspice
        self.pspice_cmd = pspice_cmd
        self.reports = reports
        self.allow_eda = allow_eda
        self.remaining = model_calls
        self.online = online
        self.reset()
        self.profile = constraints(profile) if profile is not None else None

    def reset(self):
        self.checkpoint = None
        self.filter_sources = None
        self.project = secrets.token_hex(6)
        self.saved = self.pending = self.hand = None
        self.history = []
        self.turns = []
        self.input = None
        self.profile = None
        self.revise()
        self.stage = "start"

    def revise(self):
        self.board_request = self.board_archive = self.board_checkpoint = None
        if getattr(self, "automatic", False):
            self.profile = None
        self.automatic = False
        self.gate = None
        self.power = False
        self.converter = False
        self.dual = False
        self.modular = False
        self.revision = secrets.token_hex(16)
        self.stage = "input"
        self.job = self.result = self.layout = None
        self.view = {}

    def state(self):
        config = self.profile
        view = self.view
        if (self.stage == "verified" and self.saved and self.hand is None and
                ("board" not in view or "board_guide" in view)):
            from .board_guide import defaults
            view = dict(view, board_defaults=defaults())
        operation = self.pending.get("kind") if isinstance(self.pending, dict) else None
        if view.get("study",{}).get("filter_revision"):
            # Older clients render a single-capacitor sweep for any dual study.
            # Show the current comparison via chat and omit historical runs.
            view = {k:v for k,v in view.items() if k!="study"}
        return dict(project=self.project, revision=self.revision, stage=self.stage, history=self.history,
                    model_calls=self.remaining, eda=self.allow_eda, cached=bool(self.reports),
                    profile=config and {k: config[k] for k in ("name", "parameters", "connectors")},
                    foreground=self.foreground, integrated=self.integrated, awaiting_manual=self.hand is not None,
                    manual_operation=operation if operation in ("manual_open", "manual_read") else None,
                    release_allowed=False, **view)

    def note(self, text):
        self.history.append(dict(role="assistant", text=text))

    def advance(self, body):
        action = body.get("action")
        args = {"reset": (), "configure": ("profile",), "send": ("text", "model"),
                "lookup": ("approval",), "create": ("approval",),
                "board": ("profile", "native"), "board_guide": ("text", "native"),
                "export": ("approval",), "process": ("process",)}
        ensure(type(action) is str and action in args, "未知动作")
        fields(body, ("action", "revision", *args[action]))
        ensure(body["revision"] == self.revision, "对话已变化，请重新连接查看最新进度")
        if action == "reset":
            self.reset()
            return
        ensure(not self.view.get("board_only") or action in ("board", "board_guide", "export", "process"),
               "历史核验图仅支持板级操作，请另开对话修改原理图")
        if self.stage == "checkpoint":
            ensure(action=="create" and self.checkpoint and self.allow_eda and self.integrated and
                   body["approval"]==self.view["approval"], "请先核对保存点并确认，或另开对话")
            self._create()
            return
        if self.view.get("board", {}).get("repacked"):
            ensure(action == "process", "已恢复的归档仅供工艺复核，请另开对话进行设计")
        if action in ("board", "board_guide", "export", "process"):
            self._board(body)
            return
        if self.board_request or "board" in self.view or "board_guide" in self.view:
            self.view.pop("board_guide", None)
            self.board_request = self.board_archive = self.board_checkpoint = None
            self.view.pop("board", None)
            self.revision = secrets.token_hex(16)
        if self.stage not in ("failed", "complete"):
            from .power_dialog import recognize
            from .topologies import recognize as switching
            from .dual_dialog import recognize as dual
            if (action=="send" and not self.power and not self.saved and not self.profile
                    and not self.turns and isinstance(body["text"],str)):
                if re.match(r"\s*(?:请)?查阅\s*ST\s",body["text"],re.I):
                    from .st_review import lookup
                    lookup(self,body["text"])
                    return
                if re.match(r"\s*(?:请)?查阅\s*TI",body["text"],re.I):
                    from .part_review import lookup
                    lookup(self,body["text"])
                    return
                from .module_dialog import recognize as modular
                if modular(body["text"]):
                    self.modular = self.power = True
                elif dual(body["text"]):
                    self.dual = self.power = True
                elif switching(body["text"]):
                    self.converter = self.power = True
            if action == "send" and (self.power or
                    (not self.saved and not self.profile and not self.turns and
                     isinstance(body["text"],str) and recognize(body["text"]))):
                from .power_flow import send
                send(self,body["text"],body["model"])
                return
            if self.power and action == "lookup":
                from .power_flow import preview
                if self.modular:
                    from .module_flow import preview
                ensure(self.allow_eda and self.online and self.stage == "plan" and
                       body["approval"] == self.view["approval"] == digest([self.layout,self.profile]),
                       "缺当前电源查库确认")
                preview(self)
                return
            if self.power:
                ensure(action == "create", "请开始新对话或继续电源设计")
        if self.saved and self.stage != "failed":
            if action == "send":
                self._edit(body["text"], body["model"])
                return
            ensure(action == "create" and self.allow_eda and self.stage == "preview" and self.pending
                   and body["approval"] == self.view["approval"], "请在当前预览确认改图或开始新对话")
            self._create()
            return
        ensure(self.stage not in ("complete", "failed"), "请新建独立任务，禁止重复执行")
        if action == "create":
            ensure(self.allow_eda and self.stage == "preview" and self.job is not None
                   and body["approval"] == self.view["approval"] == digest(self.job), "缺当前写入确认")
            self._create()
        elif action == "lookup":
            ensure(self.stage == "plan" and body["approval"] == self.view["approval"]
                   == digest([self.layout, self.profile]), "缺当前查库确认")
            ensure(self.allow_eda or self.reports, "本机未启用 EDA，请提供离线符号报告")
            self._preview()
        elif action == "configure":
            self.revise()
            self.profile = None
            self.profile = constraints(body["profile"])
            if self.input:
                self.input["name"] = self.profile["name"]
                self._plan()
        else:
            self._send(body["text"], body["model"])

    def _board(self, body, *, snapshot=None):
        from .board_flow import execute
        from .board_view import svg
        from .visual import Takeover
        from .workspace import fingerprint
        ensure(self.hand is None, "请先核对手改或放弃合并，再规划 PCB")
        ensure(self.saved and self.stage == "verified" and self.view.get("output") == self.saved["output"],
               "仅可接续本次已保存重开的核验版")
        if body["action"] == "process":
            self._audit_board(body["process"])
            return
        folder = self.saved["folder"]
        ensure(fingerprint(folder) == self.saved["sha256"], "原理图已变化，请先重新核验")
        if body["action"] in ("board", "board_guide"):
            guided = body["action"] == "board_guide"
            native = body["native"]
            ensure(type(native) is bool, "请选择预览方式")
            ensure(not native or self.allow_eda, "未授权原生 PCB 写入")
            if guided:
                ensure(not self.board_checkpoint and (not self.view.get("board") or
                       "board_guide" in self.view and self.board_request),
                       "已有独立板级约束或归档，请从核验图重新开始规划")
                ensure(type(body["text"]) is str and 0 < len(body["text"].strip()) <= 500,
                       "请用 1～500 字描述板框或位置")
            self.revision = secrets.token_hex(16)
            self.board_request = self.board_archive = self.board_checkpoint = None
            self.view.pop("board", None)
            if guided:
                from .board_guide import native_preview, propose
                text = body["text"].strip()
                self.history.append(dict(role="user", text="PCB 规划 · " + text))
                previous = self.view.get("board_guide", {}).get("draft")
                try:
                    profile, guide = propose(self.saved, text, previous)
                    self.view["board_guide"] = guide
                    if native:
                        profile, result, failures = native_preview(folder, profile)
                        guide["attempts"] = failures
                        if failures:
                            guide["summary"] += "。".join(failures) + f"。重算后步距 {profile['rules']['step']} µm。"
                    else:
                        result = execute(folder, profile, native=False)
                except ValueError as exc:
                    self.note("未生成 PCB 预览。"+str(exc)[:400]+" 请调整条件后重新预览。")
                    raise
                self.note(guide["summary"])
            else:
                self.view.pop("board_guide", None)
                profile = deepcopy(body["profile"])
                result = execute(folder, profile, native=native)
            ensure(result["source"]["drawing_sha256"] == self.saved["job_sha256"] and
                   result["source"]["project_sha256"] == self.saved["sha256"], "板级预览与对话工程不一致")
            layout = result.pop("board")
            approval = result["approval"]
            if native and self.integrated:
                from .board_visual import labels as stage_labels
                result["foreground"] = True
                result["steps"] = stage_labels(layout)
            if snapshot:
                ensure(self.integrated and native, "请在插件中恢复 PCB")
                result["checkpoint"] = snapshot.verify(folder,result,layout)
                result["approval"] = digest([approval,snapshot.checksum,self.revision])
            marks = result.get("footprint_silk", {}).get("marks", [])
            pth = result.get("footprint_silk", {}).get("pth")
            indexes = result.get("footprint_silk", {}).get("indexes", [])
            labels = result.get("footprint_silk", {}).get("designators")
            self.view["board"] = dict(result, image=svg(layout, marks=marks, pth=pth, indexes=indexes,
                                                      designators=labels),
                                      rules=profile["rules"], dimensions=profile["board"][2:],
                                      placements=[[p["ref"], *p["at"], p.get("side","Top"), p["rotation"]]
                                                  for p in layout["parts"]],
                                      nets=len({p["net"] for p in layout["pads"] if p["net"]}),
                                      lines=len(layout["lines"]), vias=len(layout["vias"]))
            self.board_request = profile, native, approval
            self.board_checkpoint = snapshot
            notice = "已规划双层板。"
            if labels:
                notice += (f"顶面位号 {labels[0][5]} mil，笔宽 7 mil。虚框为预留范围，"
                           "需在原生导出后核对各位号实绘高度至少 1 mm，并人工检查可读性。")
            if indexes and not (pth or {}).get("rect_windows"):
                notice += "外框扩展并将原分隔线改为外侧三角标识，需核对方向和安装空间。" + "、".join(
                    f'{i["ref"]}.{i["pin"]}' for i in indexes) + "。"
            if pth:
                pins = "、".join(f'{c["ref"]}.{c["pin"]}' for c in pth["changes"])
                least = min(c["remaining"] for c in pth["changes"])
                notice += (f"通孔修订预览 · {pins}，详见大图。按输入公差预算，最小剩余单边孔环 {least} µm。"
                           "引脚最大外形、实际套准和铜损待核实，未验证量产装配。")
                if pth.get("rect_windows"):
                    windows = pth["rect_windows"]
                    count = sum(len(w["faces"]) for w in windows)
                    notice += (f'显式直角阻焊开窗 {count} 处，详见青色轮廓。负外扩抑制对应自动窗，'
                               '在封装阻焊层补入等尺寸实心矩形。尚未实导，空窗、重叠或不支持的格式会停止验收。')
                    if any(i.get("winding") == "cw" for i in profile["silk"].get("indexes", [])):
                        notice += "指定外框按顺时针行笔，导出后仍逐笔核对方向。"
                elif pth.get("masks"):
                    notice += (f'另有 {len(pth["masks"])} 个顶贴焊盘只修改阻焊外扩，铜盘和锡膏不动。')
                if not pth.get("rect_windows") and (pth.get("masks") or
                        any(c.get("shape") == "rect" for c in pth["changes"])):
                    notice += "矩形窗导出可能出现圆角，仍须与原参考严格比对，差异将阻止验收。"
            review = result.get("routing_review", {})
            for pair in review.get("pairs", []):
                notice += (" / ".join(pair["nets"]) + f' 顶层平行段 {pair["parallel"]} µm，'
                           f'边距 {pair["gap"]} µm，线长差 {pair["skew"]} µm。')
            if "plane" in review:
                plane = review["plane"]
                notice += (f'底层 {plane["net"]} 静态参考铜 {plane["strips"]} 条，'
                           f'{len(plane["anchors"])} 个接点。')
                if plane["covered"]:
                    notice += (f'绿色虚框内回流覆盖通过，插件端允许豁免 '
                               f'{profile["rules"]["plane"]["escape"]} µm。')
            elif review:
                notice += "未检查参考面覆盖。"
            if review:
                notice += "未验证阻抗和实板信号完整性。"
            if "footprint_silk" in result:
                ink = result["footprint_silk"]
                rows = ink["changes"]
                refs = "、".join(sorted({ref for row in rows for ref in row["refs"]}))
                notice += (f"仅在新副本导入前调整 {refs or '无'} 的 {len(rows)} 个封装顶丝印图元，"
                           f"不改原库。图页摘要 {ink['after_sha256'][:12]}。")
                self.view["board"]["rules"] = dict(profile["rules"], silk=ink["settings"])
                if pth:
                    self.view["board"]["rules"]["pth"] = pth
                if marks:
                    notice += "板级顶丝印另加引脚标识，须核对方向和装配遮挡。" + "、".join(
                        f'{m["ref"]}.{m["pin"]}（{m["net"] or "NC"}）印 {m["text"]}' for m in marks) + "。"
                    if "clarity" in ink["settings"]:
                        gaps = [m for m in marks if m["advantage_um"] is not None]
                        if gaps:
                            weakest = min(gaps, key=lambda m: m["advantage_um"])
                            notice += (f'标识中心到邻脚与目标脚的距离差至少 {ink["settings"]["clarity"]} µm。'
                                       f'最小值在 {weakest["ref"]}.{weakest["pin"]}，'
                                       f'约 {weakest["advantage_um"]} µm，最近邻脚为 '
                                       + ".".join(weakest["nearest_other"]) + "。")
            if snapshot:
                notice += "已核对 PCB 保存点。确认后在新副本恢复并等待审核。"
            self.note(notice + "请核对板框、工艺和器件方向，再确认本次导出范围。")
            return
        ensure(self.board_request, "需要当前板级预览确认")
        profile, native, approval = self.board_request
        snapshot = self.board_checkpoint
        token = digest([approval,snapshot.checksum,self.revision]) if snapshot else approval
        ensure(body["approval"]==token==self.view["board"]["approval"], "需要当前板级预览确认")
        ensure(not native or self.allow_eda, "未授权原生 PCB 写入")
        if native and self.integrated:
            from .live_control import current
            from .board_checkpoint import Journal
            panel = current.get()
            ensure(panel and panel.chat is self, "请在插件确认前台 PCB 绘制")
            panel.board = self.view["board"]
            if panel.board_journal is None:
                panel.board_journal = Journal(None,self.saved,profile,panel.board["board_sha256"],snapshot)
        self.revision = secrets.token_hex(16)
        self.board_request = self.board_checkpoint = None
        self.view.pop("board_guide", None)
        self.view.pop("board", None)
        try:
            result = execute(folder, profile, approval, native=native)
        except Takeover as exc:
            self.note(str(exc))
            return
        if native:
            self.board_archive = result["package"], result["sha256"]
        self.view["board"] = result
        self.note(("原生 PCB 副本已重开核验。" if native else "已生成离线双层板候选。") +
                  "制造评审包已回读，请先人工复核。对话仍以此前的原理图为基准。")

    def _audit_board(self, process):
        from .board_flow import audit_package
        ensure(process == "jlc-green-1oz", "请明确选择 1 oz 绿油参考条件")
        item = self.view.get("board", {})
        ensure(self.board_archive and self.board_request is None and item.get("native") is True
               and item.get("mode") == "eda" and item.get("pcb") and
               self.board_archive == (item.get("package"), item.get("sha256")) and
               item["source"]["project_sha256"] == self.saved["sha256"] and
               item["source"]["drawing_sha256"] == self.saved["job_sha256"],
               "请先完成本次对话的原生 PCB 副本和评审包导出")
        # Keep the original receipt on failure, but do not show stale measurements.
        self.revision = secrets.token_hex(16)
        item.pop("fabrication", None)
        audit = audit_package(*self.board_archive, process=process)
        report = audit["fabrication"]
        ensure(audit["native"] is True and audit["release_allowed"] is False and
               audit["sha256"] == self.board_archive[1] and
               audit["project_sha256"] == item["pcb"]["project_sha256"] and
               report["board_sha256"] == item["board_sha256"] and report["release_allowed"] is False,
               "工艺复核与本次原生评审包不一致")
        # The assistant needs measured limits and outstanding checks, not every artwork primitive.
        summary = {key: report[key] for key in ("status", "release_allowed", "mask_exact",
                   "mask_within_limits", "checks", "failed", "pending")}
        summary["assembly"] = {key: report["assembly"][key]
                               for key in ("consistent", "complete", "unverified", "issues")}
        item["fabrication"] = summary
        self.note("按 1 oz 绿油条件只读复核，" +
                  (f"有 {len(report['failed'])} 项未通过。" if report["failed"] else "未发现超限项。") +
                  "请核对工艺、装配与实物。未授权制造。")

    def _send(self, text, model):
        ensure(model in ("local", "codex"), "模型选择无效")
        turns = [*self.turns, text]
        validate_turns(turns)
        if model == "codex":
            ensure(self.remaining > 0, "未授权模型或已到调用上限")
        self.revise()
        self.input = None
        data = request(turns, project_id=self.project, name=self.profile["name"] if self.profile else "接口设计")
        if model == "codex":
            from .codex import propose
            self.remaining -= 1
            data["proposal"], data["provider"] = propose(turns)
        self.turns = turns
        self.history.append(dict(role="user", text=text, provider=data["provider"]))
        self.input = data
        self._plan()

    def _plan(self):
        study = None
        if self.profile is None:
            from .gates import intent
            try:
                gate = intent(self.input)
            except ValueError as exc:
                self.stage = "blocked"
                self.note(str(exc))
                return
            if gate:
                self._gate_plan(gate)
                return
        if self.profile is None and self.input["provider"]:
            from .autodesign import propose_design
            try:
                result, profile, study = propose_design(self.input, self.online)
            except ValueError as exc:
                self.stage = "blocked"
                self.note(str(exc))
                return
            if profile and result["circuit"]:
                self.profile = constraints(profile)
                self.automatic = True
        else:
            params = self.profile["parameters"] if self.profile else {}
            result = plan(dict(schema="copperpact.planning.v1", request=self.input, parameters=params))
        self.result = result
        questions = _questions(result)
        if result["status"] in ("unsupported", "rejected"):
            self.stage = "blocked"
            self.note(_blockers(result))
        elif questions:
            self.note("\n".join(questions))
        elif not self.profile:
            self.note("本地规则需要工程约束。也可选择 Codex 后补充供电电压和可用电流，自动选型。")
        elif not result["circuit"]:
            self.note("\n".join(result["questions"]) or "选型没有得到电路。")
        else:
            self.layout = assemble(result, self.profile["connectors"])
            codes = sorted(binding_table(result, self.layout))
            self.view = dict(codes=codes, selected=result["selected"], rail=result["rail"],
                             spec=result["parameters"], approval=digest([self.layout, self.profile]))
            self.stage = "plan"
            if study:
                from .autodesign import summary
                self.view.update(study=study)
                self.note(summary(study))
            self.note("已完成选型。请检查电源分配和端子脚序，再核对库中符号与封装。")

    def _gate_plan(self, gate):
        from .gates import terminals
        if gate.get("questions"):
            self.note("\n".join(gate["questions"]))
            return
        ensure(self.online and self.allow_eda and not self.reports, "搜索新器件需要 --eda --datasheets 和实时库。")
        self.automatic = True
        self.gate = gate
        self.profile = dict(name="逻辑选型", parameters=gate, connectors=terminals())
        self.layout = dict(project_id=self.project, search=gate)
        self.view = dict(kind="logic", codes=[], selected={"logic": gate["function"]},
                         spec=dict(gate, logic_mv=gate["mv"], source="A、B", target="Y"),
                         rail=dict(allocated_ma="待核"), approval=digest([self.layout,self.profile]))
        self.stage = "plan"
        self.note(f"按 00、01、10、11 顺序，{gate['function']}的预期输出为 {gate['truth']}。"
                  "确认后搜索 TI 单门器件，解析原厂手册并核对实测符号。")

    def _gate_selection(self, job, study, source, preview):
        manual = study["manual"]
        self.profile["reference"] = dict(source=source, pins={
            ref:[row["code"], *row["pins"]] for ref,row in job["oracle"].items()})
        self.job = job
        self.view.update(preview=preview, approval=digest(job), study=study,
                         codes=sorted(p["code"] for p in job["parts"].values()),
                         selected={"logic":manual["mpn"]}, rail=dict(allocated_ma=f"静态 {manual['idle_ua']/1000:g}"))

    def _gate_preview(self):
        from .gates import research, synthesize
        job, study, source = synthesize(self.project, self.gate, *research(self.gate))
        self._gate_selection(job, study, source, preview_sheet(job, source))
        manual = study["manual"]
        if len(manual.get("attempts", [])) > 1:
            self.note("TI 手册" + manual["attempts"][0] + "，本次查库内重试成功。")
        candidate = study["candidate"]
        self.stage = "preview"
        self.note(f"查到 {manual['mpn']} · {candidate['code']} · {manual['package']}。"
                  f"手册 {manual['edition']} 第 {manual['pages']['truth']} 页真值表 {manual['truth']}，"
                  f"推荐供电 {manual['mv'][0]}～{manual['mv'][1]} mV，去耦 {manual['bypass_nf']} nF。"
                  "仅核对静态电流，动态负载和时序待审。请核对针序和布局后确认新建副本。")

    def _preview(self):
        codes = self.view["codes"]
        self.revise_preview()
        if self.gate:
            self._gate_preview()
            return
        reports = self.reports
        if not reports:
            from .library import lookup
            reports = [lookup(codes)]
        if self.automatic:
            from .datasheets import check_connectors
            check_connectors(reports, self.profile["connectors"])
        job, preview = compile_sheet(self.result, self.layout, self.profile["reference"], reports)
        self.job = job
        self.view.update(preview=preview, approval=digest(job))
        self.stage = "preview"
        self.note("独立逐脚表与设计相符。请审阅布线和引脚，确认后仅新建独立工程。")

    def revise_preview(self):
        self.revision = secrets.token_hex(16)
        self.stage = "input"
        self.view.pop("approval", None)

    def _edit(self, text, model):
        from .chat_revision import movement, project_change
        ensure(model in ("local", "codex"), "模型选择无效")
        validate_turns([text])
        self.revise_preview()
        self.pending = None
        self.stage = "verified"
        self.view.update(output=self.saved["output"], preview=self.saved["preview"])
        self.view.pop("edit", None)
        ref, _, _ = movement(text)
        provider = None
        if model == "codex":
            from .codex import propose
            ensure(self.remaining > 0, "模型调用已用完，可用本地规则移动器件。")
            self.remaining -= 1
            proposal, provider = propose([text])
            ensure(any(ref in f["quote"].upper() for f in proposal["facts"]), "模型未引用目标位号，请核对。")
        self.history.append(dict(role="user", text=text, provider=provider))
        change, preview, approval, note = project_change(self.saved, text)
        self.pending = change
        self.view.pop("output", None)
        self.view.update(edit=note, preview=preview, approval=approval)
        self.stage = "preview"
        self.note(note)

    def resume(self, folder):
        """Restore only a host-selected verified run. No client-supplied paths."""
        ensure(self.stage == "start" and not self.profile and not self.reports and self.allow_eda,
               "恢复需要 --eda，不能混用工程约束或离线库。")
        self._restore(folder)

    def resume_archive(self, folder, operation, profile):
        """Load a local export for review only. No client-chosen paths or active writer."""
        from .board_flow import repack
        ensure(self.stage == "start" and not self.profile and not self.reports and not self.allow_eda
               and not self.remaining and not self.online, "归档恢复须单独离线启动")
        self._restore(folder)
        result = repack(folder, profile, operation)
        ensure(result["source"]["project_sha256"] == self.saved["sha256"] and
               result["source"]["drawing_sha256"] == self.saved["job_sha256"], "归档来源与对话不符")
        self.board_archive = result["package"], result["sha256"]
        self.view["board"] = result
        self.history.clear()
        self.note("已从原生导出和重开记录恢复评审包。仅供只读复核，未重新写板或导出。")

    def _restore(self, folder):
        from .chat_revision import baseline
        from .gates import terminals
        job, obs, report, study, source = baseline(folder)
        if "calculation" in study:
            from .power_flow import resume
            if study["spec"].get("modular"):
                from .module_flow import resume
            resume(self,job,obs,report,study,source)
            return
        preview = preview_sheet(job, source, observed=obs)
        self.project = job["project_id"]
        self.automatic = True
        self.gate = gate = study["spec"]
        self.profile = dict(name="逻辑选型", parameters=gate, connectors=terminals())
        self.view = dict(kind="logic", spec=dict(gate, logic_mv=gate["mv"], source="A、B", target="Y"))
        self._gate_selection(job, study, source, preview)
        self.view.pop("approval")
        self._verified(report, job)
        self.note("已从本机恢复核验版。可指定单个位号、方向和距离，在副本上修改。")

    def _verified(self, report, job):
        self.job = job
        self.view["output"] = output_summary(report, True)
        self.saved = dict(folder=report["folder"], sha256=report["project_sha256"], job_sha256=digest(job),
                          output=self.view["output"], preview=self.view["preview"])
        if self.power:
            self.saved.update(power_view=deepcopy(self.view),job=job,profile=self.profile)
        self.stage = "verified"

    def _create(self):
        from .visual import Takeover
        try:
            self._execute()
        except Takeover as exc:
            self.stage = "complete"
            self.view = dict(manual=True)
            self.note(str(exc))

    def _execute(self):
        from .drawing import draw
        from .revision import revise
        # Consume approval before any I/O, including a timed-out or interrupted call.
        approval = self.view["approval"]
        if self.checkpoint is not None:
            report = self.checkpoint.execute(self, approval)
            self._after_drawing(report)
            return
        self.revise_preview()
        self.stage = "failed"
        options = {"foreground": True} if self.foreground else {}
        if self.pending and self.power and self.pending.get("kind") in ("manual_open","manual_read"):
            from .manual_power import execute
            report = execute(self,approval)
            if report is None:
                return
        elif self.pending and self.power and self.pending.get("kind")=="filter":
            from .filter_flow import execute
            report = execute(self,approval)
        elif self.pending and self.power:
            from .power_change import replacement
            from .rail_change import refeed
            apply = refeed if self.pending.get("kind")=="refeed" else replacement
            if apply is refeed and self.pending.get("policy")=="labels-only":
                options["negotiate"] = True
            if self.modular:
                from .module_change import apply
            report = apply(self.saved,self.job,approval,**options)
        elif self.pending:
            folder = self.saved["folder"]
            report = revise(folder, folder, self.pending, approval, **options)
        else:
            report = draw(self.job, approval, **options)
        self._after_drawing(report)

    def _after_drawing(self, report):
        from .revision import snapshot
        ok = report["consistent"] and report["observation_identity"] == "matched"
        if ok:
            job, _, _, sha = snapshot(report["folder"])
            ensure(sha == report["project_sha256"], "重开后工程发生变动")
            if self.power:
                from .power_change import check_values
                ensure(job==self.job, "保存的电源方案与预览不符")
                if self.modular:
                    from .module_flow import verify
                    verify(job,self.view["study"])
                else:
                    self.view["feedback"] = check_values(report["folder"],self.view["study"])
            self._verified(report, job)
            self.note(("改图副本" if self.pending else "新工程") +
                      "已保存并重开，逐脚、封装、连线和原生规则核验通过。仍需人工审图。" +
                      ("滤波改版仅供复核。再次改图请恢复原核验版。" if self.view.get("filter_result") else
                       "可继续增删欠压保护、外部使能或状态指示灯。" if self.modular else
                       "可继续修改 A 路输出电压或输入范围。"+("输入「打开手工副本」可调整器件、导线和标注。" if self.foreground else "") if self.dual else
                       "可继续指定新的输出电压。" if self.power else "可继续输入位号和移动距离。"))
        else:
            self.view["output"] = output_summary(report, False)
            self.note("重开核验发现差异，已保留现场。禁止复用此次确认。")
        if self.automatic:
            from .drawing import store
            from .workspace import run_folder
            # Keep the original quotes and model transcript out of the EDA project.
            store(run_folder(report["folder"]), "selection.json", dict(
                schema="copperpact.selection.v1", project_id=self.project, drawing_sha256=digest(self.job),
                study=self.view["study"], reference=self.profile["reference"],
                connectors=self.profile["connectors"], release_allowed=False))


def output_summary(report, ok):
    return dict(folder=report["folder"], checks={k:len(v) for k,v in report["checks"].items()},
                verified=ok, bridge=report["bridge"], sha256=report["project_sha256"],
                preview_sha256=report["preview_sha256"])
