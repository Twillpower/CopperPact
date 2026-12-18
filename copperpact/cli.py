"""命令边界只处理参数、显示和进程状态。"""

import argparse
import json

from . import __version__
from .power import check_power


_EXIT = {"screened": 0, "rejected": 1, "invalid": 2, "clarify": 3}


class _Once(argparse.Action):
    """重复指定数值时停止，防止第二个值静默覆盖第一个值。"""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"{option_string} 只能指定一次")
        setattr(namespace, self.dest, values)


def main(argv: list[str] | None = None) -> int:
    # 禁用缩写，避免添加新选项后，原先的简写被解释为其他操作。
    parser = argparse.ArgumentParser(
        prog="copperpact", description="CopperPact 铜契 · 离线工具", allow_abbrev=False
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

    args = parser.parse_args(argv)
    if args.command == "power":
        report = check_power(args.voltage, args.current, args.max_voltage)
        # 语法正确的请求即使被拒绝也有完整报告，宿主可按退出码分流。
        print(json.dumps(report, ensure_ascii=False) if args.json else report["message"])
        return _EXIT[report["status"]]
    parser.error("未知操作")
