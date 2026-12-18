"""命令边界只处理参数、显示和进程状态。"""

import argparse
import json
import sys

from . import __version__, design, wish
from .codex import HostError
from .power import check_power


_EXIT = {"screened": 0, "rejected": 1, "invalid": 2, "clarify": 3, "review_required": 5}


class _Once(argparse.Action):
    """重复指定数值时停止，防止第二个值静默覆盖第一个值。"""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} 只能指定一次")
        setattr(namespace, self.dest, values)


def main(argv: list[str] | None = None) -> int:
    # 禁用缩写，避免添加新选项后，原先的简写被解释为其他操作。
    parser = argparse.ArgumentParser(
        prog="copperpact", description="CopperPact 铜契 · 硬件设计助手", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"CopperPact {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    power = commands.add_parser(
        "power", allow_abbrev=False, help="LoadLab 30 持续工作点初筛",
        description="只检查同时持续吸收的端电压和电流。缺项时追问，禁止代入铭牌猜测。",
        epilog="示例  copperpact power --voltage 24V --current 2A",
    )
    power.add_argument("--voltage", action=_Once, metavar="V", help="标称端电压，如 24V")
    power.add_argument("--current", action=_Once, metavar="A", help="持续吸收电流，如 1250mA")
    power.add_argument("--max-voltage", action=_Once, metavar="V", help="可选最高端电压，如 26.4V")
    power.add_argument("--json", action="store_true", help="标准输出只写一份 JSON 报告")

    request = commands.add_parser(
        "wish", allow_abbrev=False, help="通过 Codex 澄清许愿，或离线回放",
        description="--codex 会向现有 Codex 发送原话及回答。不要输入凭据或私有工程。")
    mode = request.add_mutually_exclusive_group(required=True)
    mode.add_argument("--codex", action="store_true", help="使用本机已登录的 Codex，可能消耗额度")
    mode.add_argument("--replay", action=_Once, metavar="FILE", help="离线重算 requirements.json")
    request.add_argument("text", nargs="?", help="许愿原话")
    request.add_argument("--reply", action="append", default=[], help="补充回答，可按顺序重复")
    request.add_argument("--save", action="store_true", help="将含原话的记录保存至 runs 新目录")
    request.add_argument("--json", action="store_true", help="标准输出只写需求 JSON")

    draft = commands.add_parser(
        "design", allow_abbrev=False, help="复核需求并生成 LoadLab 30 电路草案",
        description="离线计算。退出 5 表示草案仍需审核，不能制造或上电。")
    draft.add_argument("file", metavar="FILE", help="P1 需求文件或手写示例")
    draft.add_argument("--save", action="store_true", help="保存含原话的 design.json 至 runs 新目录")
    draft.add_argument("--json", action="store_true", help="标准输出写 JSON")

    fragment = commands.add_parser(
        "schematic", allow_abbrev=False, help="新建并回读 LoadLab 原理图",
        description="使用本机半离线 EDA 系统库，生成独立待审工程。不会修改已有工程。")
    fragment.add_argument("file", metavar="FILE", help="P1 需求记录")
    fragment.add_argument("--stage", choices=("divider", "feedback", "power"), default="divider",
                          help="默认双分压，feedback 增加运放和反馈，power 再接入主功率通路")
    fragment.add_argument("--json", action="store_true", help="输出检查记录")
    args = parser.parse_args(argv)
    if args.command == "schematic":
        from .eda import EdaError
        from .schematic import generate
        try:
            report = generate(args.file, args.stage)
        except ValueError as exc:
            print(f"无效需求 · {exc}", file=sys.stderr)
            return 2
        except (EdaError, OSError) as exc:
            print(f"原理图片段未通过 · {exc}", file=sys.stderr)
            return 4
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
        elif "project" in report:
            counts = report["counts"]
            print(f"{report['scope']} · 重开核对通过 · {counts['parts']} 件 / "
                  f"{counts['pins']} 脚 / {counts['nets']} 网")
            for n, group in enumerate(report["proposals"], 1):
                if group["status"] == "derate":
                    print(f"第 {n} 档降额待确认 · {group['requested_ma']} → {group['proposed_ma']} mA")
            print(report["project"])
        else:
            print(design.render(report) if "reason" not in report else report["reason"])
        return _EXIT[report["status"]]
    if args.command in ("wish", "design"):
        if args.command == "wish":
            if args.codex and not args.text:
                request.error("请提供许愿原话")
            if not args.codex and (args.text is not None or args.reply):
                request.error("离线回放不能附带新原话或回答")
        try:
            status, body = wish.run(args) if args.command == "wish" else design.run(args)
        except HostError as exc:
            print(exc, file=sys.stderr)
            return 4
        except OSError:
            print("无法读取需求或写入本地记录，请检查目录权限。", file=sys.stderr)
            return 4
        except ValueError as exc:
            print(f"无效需求 · {exc}", file=sys.stderr)
            return 2
        print(body)
        return _EXIT[status]
    if args.command == "power":
        report = check_power(args.voltage, args.current, args.max_voltage)
        # 语法正确的请求即使被拒绝也有完整报告，宿主可按退出码分流。
        print(json.dumps(report, ensure_ascii=False) if args.json else report["message"])
        return _EXIT[report["status"]]
    parser.error("未知操作")
