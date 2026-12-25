"""Explicit offline, model and replay paths. No EDA or case engine is loaded."""

import argparse
import json
import sys

from . import __version__
from .constraints import milli, power_check
from .intent import analyze, reply, request, restore
from .legacy import import_v1
from .records import read_request, save

EXIT = {"screened": 0, "rejected": 1, "design_conflict": 1, "clarify": 3, "review_required": 5, "unsupported": 6}


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} 只能指定一次")
        setattr(namespace, self.dest, values)


def parser():
    root = argparse.ArgumentParser(prog="copperpact", allow_abbrev=False,
                                   description="CopperPact 铜契 · 需求、原理图与 PCB 评审，写入须单独确认")
    root.add_argument("--version", action="version", version=f"CopperPact {__version__}")
    commands = root.add_subparsers(dest="command", required=True)

    def command(label, help_text):
        cmd = commands.add_parser(label, help=help_text, description=help_text, allow_abbrev=False)
        cmd.add_argument("--json", action="store_true", help="只输出结构化报告")
        return cmd

    wish = command("wish", "分析原话，默认离线。显式选择 Codex 订阅才发送原话")
    wish.add_argument("text", nargs="?")
    mode = wish.add_mutually_exclusive_group()
    for flag, help_text in [("replay", "重算 v2 请求或报告"), ("import-v1", "只读导入旧档"),
                            ("resume", "基于指定版本追加回答")]:
        mode.add_argument("--" + flag, action=Once, metavar="FILE", help=help_text)
    channel = wish.add_mutually_exclusive_group()
    channel.add_argument("--codex", action="store_true", help="使用 Codex 的 ChatGPT 登录")
    channel.add_argument("--openai-subscription", action="store_true", dest="codex",
                         help="通过 Codex CLI 发送本次项目全部原话，可能消耗订阅额度")
    wish.add_argument("--project", action=Once, help="稳定项目 ID")
    wish.add_argument("--name", action=Once, help="仅用于显示的项目名称")
    wish.add_argument("--revision", action=Once, help="续答所依据的完整需求摘要")
    wish.add_argument("--reply", action="append", default=[], help="追加回答，可重复")
    wish.add_argument("--save", action="store_true", help="将含原话的报告另存为 runs 下的新文件")
    command("preview", "离线重算需求或方案报告").add_argument("file")
    plan = command("plan", "离线重算需求并组合模块，输出待审方案")
    plan.add_argument("file")
    plan.add_argument("--save", action="store_true", help="另存完整报告到 runs")
    compare = command("compare", "复算同一项目的两份方案报告，比较器件和端点")
    compare.add_argument("before")
    compare.add_argument("after")
    logical = command("folio-check", "只读核对多页设计、独立逐脚表和跨页范围")
    logical.add_argument("file")
    logical.add_argument("--expected", required=True, action=Once)
    folio = command("folio", "预览多页图纸，--approve 完整摘要才在真实 EDA 新建工程")
    folio.add_argument("file")
    folio.add_argument("--expected", required=True, action=Once)
    folio.add_argument("--symbols", required=True, action="append")
    mode = folio.add_mutually_exclusive_group()
    mode.add_argument("--approve", action=Once)
    mode.add_argument("--observed", action=Once)
    edit = command("folio-edit", "盘点多页人工修改，在独立副本更新经核对的说明文字")
    edit.add_argument("base")
    edit.add_argument("current")
    edit.add_argument("--changes", action=Once)
    edit.add_argument("--strict", action="store_true", help="锁定状态未知时也禁止修改")
    edit.add_argument("--approve", action=Once)
    envelope = command("envelope", "核对分段保护、误差和工作点的静态余量")
    envelope.add_argument("file")
    envelope.add_argument("--alternatives", action="store_true", help="试算降额边界，保留原始判定")
    preserve = command("pcb-preserve", "只读核对人工保存版与只增不改的板级变更")
    for name in ("base", "saved", "candidate", "scope"):
        preserve.add_argument(name)
    electrical = command("electrical", "按有单位的独立约束核对供电、复位、顺序及接口")
    electrical.add_argument("file")
    electrical.add_argument("--design", required=True, action=Once)
    electrical.add_argument("--drawing", action=Once, help="复核已关闭的原生多页工程及其网表")
    board = command("board", "从已核验原理图规划双层板，确认后生成制造评审包")
    board.add_argument("folder", help="已保存重开的原理图目录")
    board.add_argument("profile", help="板框、机械限制与布线工艺 JSON")
    board.add_argument("--native", action="store_true", help="批准后在真实 EDA 新副本写入、重开和导出")
    board.add_argument("--approve", action=Once, help="预览的完整单次确认码")
    board.add_argument("--recover", action=Once, help="已保存并重开过的 PCB 副本，只读重核和导出")
    audit = command("board-audit", "按独立保存的摘要只读复核评审包和光绘文件")
    audit.add_argument("file")
    audit.add_argument("--sha256", action=Once, required=True)
    audit.add_argument("--process", action=Once, help="选择 jlc-green-1oz 参考条件或提供工艺 JSON")
    audit.add_argument("--assembly", action=Once, help="独立装配基准 JSON，需同时指定工艺")
    audit.add_argument("--legend-out", action=Once, help="在新目录生成独立的顶面丝印候选和对照报告")
    pcb = command("pcb-place", "离线初排 PCB 顶层器件或核对读回的原点坐标")
    pcb.add_argument("file")
    pcb.add_argument("--observed", action=Once, help="含输入摘要、单位和原点坐标的独立读回")
    refine = command("pcb-refine", "按焊盘对优化顶层位置和方向")
    refine.add_argument("spec")
    refine.add_argument("points")
    refine.add_argument("request")
    command("pcb-route", "按优先级生成短线及获准的过孔候选").add_argument("file")
    command("pcb-rules", "核对 PCB 制造约束与隔离带").add_argument("file")
    command("pcb-fanout", "规划焊盘至内层分区的接入").add_argument("file")
    command("pcb-batch", "分网络规划外层增量走线和过孔").add_argument("file")
    command("pcb-reroute", "预留密集出口并重布明确允许的自动铜线").add_argument("file")
    command("pcb-coupled", "规划受约束的时钟与成对走线").add_argument("file")
    command("pcb-impedance", "预检外层微带与差分截面").add_argument("file")
    command("pcb-widen", "预览已授权铜线的局部加宽").add_argument("file")
    command("pcb-stack", "预检内层供电分区、铜颈和参考面").add_argument("file")
    sync = command("pcb-check", "核对原理图物理引脚、PCB 网表和实际焊盘")
    sync.add_argument("source")
    sync.add_argument("board")
    draw = command("draw", "默认离线预览，--approve 完整摘要才在真实 EDA 新建工程")
    draw.add_argument("file")
    draw.add_argument("--expected", required=True, action=Once)
    draw.add_argument("--library", required=True, action=Once)
    draw.add_argument("--symbols", action="append", metavar="PATH",
                      help="读取含符号几何的查库报告，可重复指定")
    mode = draw.add_mutually_exclusive_group()
    mode.add_argument("--approve", action=Once, help="按本次预览摘要新建独立工程")
    mode.add_argument("--observed", action=Once, help="仅离线比较已有回读")
    capture = command("capture", "真实 EDA 在副本重读手动保存版本")
    capture.add_argument("folder")
    capture.add_argument("--real-eda", action="store_true", required=True)
    locks = command("locks", "离线检查已回读工程的原生锁定证据")
    locks.add_argument("folder")
    revise = command("revise", "离线预览局部移动，明确确认后仅在副本执行")
    revise.add_argument("base")
    revise.add_argument("current")
    revise.add_argument("change")
    revise.add_argument("--approve", action=Once)
    power = command("power", "给定单个持续工况，按显式上限计算")
    for key in ("voltage", "current", "max-voltage", "limit"):
        power.add_argument("--" + key, action=Once)
    for key in ("design", "schematic"):
        cmd = command(key, "方案使用 plan，未提供工程执行能力")
        cmd.add_argument("file")
        if key == "schematic":
            cmd.add_argument("--stage", action=Once)
    return root


def _wish(args):
    if args.replay is not None or args.import_v1 is not None:
        if (args.text is not None or args.reply or args.codex or args.revision is not None
                or args.name is not None or (args.replay is not None and args.project is not None)):
            raise ValueError("回放或导入不可混用新输入、确认或模型调用")
        if args.replay is not None:
            return restore(read_request(args.replay)[0])
        return import_v1(*read_request(args.import_v1), args.project)

    if args.resume is not None:
        if (not args.reply or args.text is not None or args.name is not None
                or not args.project or not args.revision):
            raise ValueError("续答需要 --project、--revision 和 --reply")
        result = reply(read_request(args.resume)[0], args.reply[0], args.project, args.revision)
        data = request(result["turns"] + args.reply[1:], project_id=args.project,
                       name=result["name"], origin=result["origin"])
    else:
        if args.text is None or args.revision is not None:
            raise ValueError("需要原话，--revision 仅用于续答")
        data = request([args.text, *args.reply], project_id=args.project,
                       name="未命名" if args.name is None else args.name)
    if args.codex:
        from .codex import HostError, propose
        try:
            data["proposal"], data["provider"] = propose(data["turns"])
        except HostError as exc:
            raise OSError(str(exc)) from exc
    return analyze(data)


def _power(args):
    checks, questions = [], []
    for raw, unit in [(args.voltage, "V"), (args.current, "A"), (args.max_voltage, "V"), (args.limit, "W")]:
        if raw is not None:
            milli(raw, unit)
    if not args.voltage or not args.current:
        questions.append("请补充同一端口的工作电压和电流。")
    else:
        checks.append(power_check(args.voltage, args.current, args.limit))
        if args.max_voltage is not None:
            checks.append(power_check(args.max_voltage, args.current, args.limit))
            if checks[1]["mv"] < checks[0]["mv"]:
                raise ValueError("最高电压不能低于标称值")
    if args.limit is None:
        questions.append("请通过 --limit 明确功率上限。")
    status = "clarify" if questions else (
        "rejected" if any(row["margin_uw"] < 0 for row in checks) else "screened")
    return dict(schema="copperpact.power.v2", status=status, checks=checks, questions=questions,
                release_allowed=False)


def watts(uw):
    whole, fraction = divmod(uw, 1000000)
    return f"{whole}.{fraction:06}".rstrip("0").rstrip(".") + " W"


def _draw(args):
    from .contract import digest
    from .sheet import prepare, design_check, verify
    data, expected, library = (read_request(path)[0] for path in (args.file, args.expected, args.library))
    shapes = None
    if args.symbols:
        from .library import symbol_shapes
        shapes = symbol_shapes((read_request(path)[0] for path in args.symbols), library)
    job = prepare(data, expected, library, shapes=shapes)
    if args.observed is not None:
        result = verify(job, read_request(args.observed)[0])
        result["mode"] = "offline"
    elif args.approve is not None:
        from .drawing import draw
        result = draw(job, args.approve)
        result["mode"] = "eda"
    else:
        errors = design_check(job)
        from .routing import preview_routes
        planned = preview_routes(job) if shapes and not errors else None
        return dict(mode="preview", status="rejected" if errors else "review_required",
                    input_sha256=digest(job), page=job["page"], changes=job["parts"],
                    routes=planned, checks={"design_reference":errors},
                    release_allowed=False, **({"divider_checks": job["divider_checks"]}
                                             if "divider_checks" in job else {}))
    result["status"] = "review_required" if result["consistent"] else "rejected"
    return result


def _placement(args):
    from .contract import fields
    from .pcb_place import check, place
    spec = read_request(args.file)[0]
    planned = place(spec)
    if args.observed is None:
        return dict(planned, mode="preview")
    data = read_request(args.observed)[0]
    fields(data, ("unit", "points", "input_sha256"))
    if data["unit"] != planned["unit"] or data["input_sha256"] != planned["input_sha256"]:
        raise ValueError("PCB 读回的单位或约束摘要不符")
    measured = check(spec, data["points"])
    changed = sorted(ref for ref, point in planned["points"].items()
                     if point != measured["points"][ref])
    return dict(measured, mode="offline", changed=changed, consistent=not changed,
                status="rejected" if changed else "review_required")


def render(result):
    if result.get("mode") in ("preview", "offline", "eda"):
        return json.dumps(result, ensure_ascii=False, indent=2)
    if result.get("schema") in ("copperpact.plan.v1", "copperpact.comparison.v1"):
        lines = [f"CopperPact · {result['status']} · {result['project_id']} · 仅供评审"]
        for key in ("selected", "rail", "removed", "added", "changed", "direction", "retained", "nets"):
            if key in result:
                lines.append(key + " · " + json.dumps(result[key], ensure_ascii=False))
        if result.get("cost"):
            cost = result["cost"]
            amount = "暂无可用报价" if cost["known_fen"] is None else f"模块已知小计 {cost['known_fen']} 分"
            lines.append(amount + " · 缺价 " + (", ".join(cost["missing"]) or "无"))
        for check in result.get("checks", []):
            margin = check["margin_uw"]
            lines.append(watts(check["power_uw"]) + (" · 未指定上限" if margin is None else " · 余量 " + watts(margin)))
        for key, rows in result.get("candidates", {}).items():
            for row in rows:
                if row["excluded"]:
                    lines.append(f"{key} · {row['code']} · 排除 " + ", ".join(row["excluded"]))
        lines.extend(c["reason"] for c in result.get("conflicts", []))
        reasons = {"data_isolation": "缺少信号隔离能力", "isolated_power": "缺少隔离供电能力",
                   "single_domain": "需要电平转换或独立供电域", "conversion": "缺少接口转换路径",
                   "resources": "请核对上游需要的引脚资源", "exclusive_pins": "外部引脚重复占用",
                   "current_budget": "分配电流超过可用电流", "allocations": "电流分配与选用模块不一致",
                   "direction": "缺少匹配的方向控制", "supply": "供电来源与上游不匹配",
                   "ambiguous_or_unknown_conversion": "请明确单个上游和下游接口及转换方向"}
        lines.extend(result["questions"])
        lines.extend(reasons.get(g, g) for g in result["gaps"])
        return "\n".join(lines)
    lines = [f"CopperPact · {result['status']} · 仅需求分析"]
    if "project_id" in result:
        lines.append(f"{result['name']} · {result['project_id']} · {result['revision']}")
        for fact in result["facts"]:
            label = "模型摘录" if fact.get("proposed") else "原话"
            lines.append(f"{label} {fact['source_turn']} · {fact['kind']} · {fact['quote']}")
    for c in result.get("checks", []):
        text = f"{c['mv']} mV × {c['ma']} mA = {watts(c['power_uw'])}"
        margin = c["margin_uw"]
        if margin is not None:
            text += (" · 超出 " if margin < 0 else " · 余量 ") + watts(abs(margin))
        lines.append(text)
    for conflict in result.get("conflicts", []):
        lines.append(conflict["reason"] + " · " + " / ".join(f["quote"] for f in conflict["sources"]))
    if result["status"] == "clarify":
        lines.append("请确认 · " + result["questions"][0])
        if len(result["questions"]) > 1:
            lines.append("其余待核问题见 --json。")
    lines.extend(result.get("gaps", []))
    return "\n".join(lines)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "wish":
            result = _wish(args)
            if args.save:
                print(save(result).as_posix(), file=sys.stderr)
        elif args.command == "preview":
            from .contract import PLAN
            from .planning import replay
            record = read_request(args.file)[0]
            result = replay(record) if record.get("schema") == PLAN else restore(record)
        elif args.command == "plan":
            from .planning import plan
            result = plan(read_request(args.file)[0])
            if args.save:
                print(save(result).as_posix(), file=sys.stderr)
        elif args.command == "compare":
            from .planning import compare
            result = compare(read_request(args.before)[0], read_request(args.after)[0])
        elif args.command == "folio-check":
            from .folio import preflight
            result = preflight(read_request(args.file)[0], read_request(args.expected)[0])
        elif args.command == "folio":
            from .folio_host import execute
            result = execute(read_request(args.file)[0], read_request(args.expected)[0],
                             [read_request(s)[0] for s in args.symbols], args.approve,
                             read_request(args.observed)[0] if args.observed else None)
        elif args.command == "folio-edit":
            from .folio_edit import execute
            from .contract import fields
            changes = None
            if args.changes is not None:
                data = read_request(args.changes)[0]
                fields(data, ("changes",))
                changes = data["changes"]
                if type(changes) is not list:
                    raise ValueError("修改清单需要列表")
            result = execute(args.base, args.current, changes, args.approve, args.strict)
        elif args.command == "envelope":
            from .envelope import assess
            result = dict(assess(read_request(args.file)[0], alternatives=args.alternatives), mode="offline")
        elif args.command == "pcb-preserve":
            from .pcb_preserve import compare
            result = compare(*(read_request(p)[0] for p in (args.base, args.saved, args.candidate, args.scope)))
        elif args.command == "electrical":
            from .electrical import assess
            result = assess(read_request(args.file)[0], read_request(args.design)[0], args.drawing)
        elif args.command == "board-audit":
            from .board_flow import audit_package
            process = args.process
            if process is not None and process != "jlc-green-1oz":
                process = read_request(process)[0]
            result = audit_package(args.file, args.sha256, process=process,
                                   assembly=read_request(args.assembly)[0] if args.assembly else None,
                                   legend_out=args.legend_out)
        elif args.command == "board":
            from .board_flow import execute
            result = execute(args.folder, read_request(args.profile)[0], args.approve,
                             native=args.native, recover=args.recover)
        elif args.command == "pcb-place":
            result = _placement(args)
        elif args.command == "pcb-refine":
            from .pcb_refine import refine
            result = dict(refine(*(read_request(p)[0] for p in
                                   (args.spec, args.points, args.request))), mode="preview")
        elif args.command == "pcb-route":
            from .pcb_route import route
            result = route(read_request(args.file)[0])
        elif args.command == "pcb-rules":
            from .pcb_rules import check_rules
            result = dict(check_rules(read_request(args.file)[0]), mode="offline")
        elif args.command == "pcb-fanout":
            from .pcb_fanout import fanout
            result = fanout(read_request(args.file)[0])
        elif args.command == "pcb-batch":
            from .pcb_batch import batch
            result = batch(read_request(args.file)[0])
        elif args.command == "pcb-reroute":
            from .pcb_reroute import reroute
            result = reroute(read_request(args.file)[0])
        elif args.command == "pcb-coupled":
            from .pcb_coupled import coupled
            result = coupled(read_request(args.file)[0])
        elif args.command == "pcb-impedance":
            from .pcb_impedance import impedance
            result = impedance(read_request(args.file)[0])
        elif args.command == "pcb-widen":
            from .pcb_widen import widen
            result = widen(read_request(args.file)[0])
        elif args.command == "pcb-stack":
            from .pcb_stack import check_stack
            result = check_stack(read_request(args.file)[0])
        elif args.command == "pcb-check":
            from .pcb_check import compare_pads
            result = compare_pads(read_request(args.source)[0], read_request(args.board)[0])
        elif args.command == "draw":
            result = _draw(args)
        elif args.command in ("capture", "revise", "locks"):
            from .revision import revise, capture, inspect_locks
            try:
                if args.command == "locks":
                    result = inspect_locks(args.folder)
                elif args.command == "capture":
                    result = capture(args.folder)
                else:
                    result = revise(args.base, args.current, read_request(args.change)[0], args.approve)
            except (KeyError, TypeError, IndexError, AttributeError) as exc:
                raise ValueError("工程记录不完整，不能确认局部移动") from exc
            if "consistent" in result:
                result.update(mode="eda", status="review_required" if result["consistent"] else "rejected")
        elif args.command == "power":
            result = _power(args)
        else:
            result = dict(status="unsupported", release_allowed=False,
                          gaps=["方案使用 plan，旧版复跑见 docs/r0.md。未操作工程。"])
        print(json.dumps(result, ensure_ascii=False) if args.json else render(result))
        return EXIT[result["status"]]
    except (ValueError, RecursionError) as exc:
        print(f"输入无效 · {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"操作失败 · {exc}", file=sys.stderr)
        return 4
