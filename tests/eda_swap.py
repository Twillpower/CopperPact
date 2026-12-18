"""手动集成反例。仅在显式执行 python -m tests.eda_swap 时启动本机 EDA。"""

from copperpact.eda import EdaError, Project, require
from copperpact.schematic import SCRIPT, verify


def main():
    # 仅替换新图 J1 的标签顺序，两个分压链不变。原生规则仍应通过。
    source = SCRIPT.read_text("utf8")
    pins = '["DAC_BUF","I_SET","AGND","V_DIV","DUT_POS"]'
    require(source.count(pins) == 1, "无法定位测试注入点")
    project = Project()
    print(project.folder, flush=True)
    script = project.folder / "swapped.js"
    script.write_text(source.replace(pins, '["DAC_BUF","V_DIV","AGND","I_SET","DUT_POS"]'), "utf8")
    project.initialize()
    with project.opened():
        project.invoke(script, action="create")
    with project.opened():
        result = project.invoke(SCRIPT, action="read")
    require(result["rules"] == [], "反例自身有规则问题")
    try:
        verify(result)
    except EdaError as e:
        require(str(e).startswith("J1 预期"), "未定位 J1")
        print("DRC 0，预期拦截", e)
    else:
        raise EdaError("漏检交换")
    header = next(p for p in result["parts"] if p["ref"] == "J1")
    header["pins"]["2"], header["pins"]["4"] = header["pins"]["4"], header["pins"]["2"]
    verify(result)  # 内存中还原两脚后，剩余部分必须与正例相符。


if __name__ == "__main__":
    main()
