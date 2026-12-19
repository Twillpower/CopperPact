"""Explicit offline, model and replay paths. No EDA or case engine is loaded."""

import argparse
import json
import sys

from . import __version__
from .constraints import milli, power_check
from .intent import analyze, reply, request, restore
from .legacy import import_v1
from .records import read_request, save

EXIT = {"screened": 0, "rejected": 1, "clarify": 3, "unsupported": 6}


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} 只能指定一次")
        setattr(namespace, self.dest, values)


def parser():
    root = argparse.ArgumentParser(prog="copperpact", allow_abbrev=False,
                                   description="CopperPact 铜契 · 硬件需求分析，未授权工程操作")
    root.add_argument("--version", action="version", version=f"CopperPact {__version__}")
    commands = root.add_subparsers(dest="command", required=True)

    def command(label, help_text):
        cmd = commands.add_parser(label, help=help_text, description=help_text, allow_abbrev=False)
        cmd.add_argument("--json", action="store_true", help="只输出结构化报告")
        return cmd

    wish = command("wish", "分析原话，默认离线。显式指定 --codex 才发送原话")
    wish.add_argument("text", nargs="?")
    mode = wish.add_mutually_exclusive_group()
    for flag, help_text in [("replay", "重算 v2 请求或报告"), ("import-v1", "只读导入旧档"),
                            ("resume", "基于指定版本追加回答")]:
        mode.add_argument("--" + flag, action=Once, metavar="FILE", help=help_text)
    wish.add_argument("--codex", action="store_true", help="向 Codex 发送本次项目全部原话，可能消耗额度")
    wish.add_argument("--project", action=Once, help="稳定项目 ID")
    wish.add_argument("--name", action=Once, help="仅用于显示的项目名称")
    wish.add_argument("--revision", action=Once, help="续答所依据的完整需求摘要")
    wish.add_argument("--reply", action="append", default=[], help="追加回答，可重复")
    wish.add_argument("--save", action="store_true", help="将含原话的报告另存为 runs 下的新文件")
    command("preview", "离线重算并展示指定的 v2 记录").add_argument("file")
    power = command("power", "给定单个持续工况，按显式上限计算")
    for key in ("voltage", "current", "max-voltage", "limit"):
        power.add_argument("--" + key, action=Once)
    for key in ("design", "schematic"):
        cmd = command(key, "当前版本仅分析需求，未提供工程执行能力")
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


def render(result):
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
            result = restore(read_request(args.file)[0])
        elif args.command == "power":
            result = _power(args)
        else:
            result = dict(status="unsupported", release_allowed=False,
                          gaps=["R1 仅分析需求，旧版复跑见 docs/r0.md。未操作工程。"])
        print(json.dumps(result, ensure_ascii=False) if args.json else render(result))
        return EXIT[result["status"]]
    except (ValueError, RecursionError) as exc:
        print(f"输入无效 · {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"操作失败 · {exc}", file=sys.stderr)
        return 4
