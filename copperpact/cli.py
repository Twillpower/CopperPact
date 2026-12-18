"""命令边界只处理参数、显示和进程状态。"""

import argparse

from . import __version__


def main(argv: list[str] | None = None) -> int:
    # 禁用缩写，避免添加新选项后，原先的简写被解释为其他操作。
    parser = argparse.ArgumentParser(
        prog="copperpact", description="CopperPact 铜契 · 离线工具", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"CopperPact {__version__}")
    parser.parse_args(argv)
    parser.error("请指定操作，使用 --help 查看帮助")
