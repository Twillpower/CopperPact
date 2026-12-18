"""仅显式执行的 EDA 反例。在全新功率图交换 U1B 输入，绝不操作实物。"""

from copperpact.eda import EdaError, Project, require
from copperpact.schematic import SCRIPT, verify


def main():
    source = SCRIPT.read_text("utf8")
    pair = '"I_SET","FB_NEG","GATE_DRIVE"'
    require(source.count(pair) == 1, "反馈脚注入点已变化")
    project = Project()
    print(project.folder, flush=True)
    faulty = project.folder / "reversed.js"
    faulty.write_text(source.replace(pair, '"FB_NEG","I_SET","GATE_DRIVE"'), "utf8")
    project.initialize()
    with project.opened():
        project.invoke(faulty, action="create", stage="power")
    with project.opened():
        data = project.invoke(SCRIPT, action="read", stage="power")
    require(data["rules"] == [], "故障图自身未通过原生规则")
    try:
        verify(data, "power")
    except EdaError as exc:
        require(str(exc).startswith("U1 预期"), "定位对象不符")
        print("DRC 0，已拦截", exc)
    else:
        raise EdaError("未检出反馈反接")
    pins = next(p for p in data["parts"] if p["ref"] == "U1")["pins"]
    pins["5"], pins["6"] = pins["6"], pins["5"]
    verify(data, "power")  # 原件保留故障，内存中还原后必须没有其他差异。


if __name__ == "__main__":
    main()
