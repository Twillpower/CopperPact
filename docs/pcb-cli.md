# PCB 初排命令

在仓库根目录运行 `python -B -X utf8 -S -m unittest tests.test_pcb_cli tests.test_pcb_place` 可离线复核上述入口，预期退出 0。

## 先核对原理图与 PCB 端点

从同一版原理图的原生网表独立提取预期，另从 PCB 网表和实际焊盘提取读回。先验证每个物理引脚与一个焊盘一一对应。无编号机械焊盘、多焊盘共脚、并号和需要换脚的封装不适用。不同封装即使焊盘号相同也要拒绝。

```powershell
python -B -X utf8 -S -m copperpact pcb-check source.json board-pads.json --json
```

两个文件都需要 source_sha256 字段，绑定同一已核实原理图的工程指纹。原理图对象还含 parts 列表，PCB 对象含 components 列表。列表每项的 ref、uid、code、footprint 分别是位号、物理器件标识、料号和项目内封装标识。原理图项另有 pins，PCB 项另有 pins 和 pads，分别记录网表和物理焊盘。端点均为二元列表的列表，每对为字符串脚号与网名。显式空接用 JSON null。不得合并重号、凭网络数量推断连接或用 PCB 网表代填实际焊盘。

退出 5 表示端点一致仍待审，1 表示读回不一致，2 表示结构、摘要格式、重复标识或脚号无效。此项不判断铜线连通性、位置、封装几何或物理安全。先处理差异，再从独立来源重新提取。

## 初排与位置核对

在仓库根目录用 Python 3.11 或更新版本执行。输入为 [PCB 初排约束](pcb-place.md) 指定的 JSON 对象，坐标单位为整数微米。以原生封装原点为基准，不能用丝印中心或约略的封装名称代替。命令离线运行，只读指定文件。

```powershell
python -B -X utf8 -S -m copperpact pcb-place board.json --json
python -B -X utf8 -S -m copperpact pcb-place board.json --observed points.json --json
```

首条命令返回输入摘要、每件原点和外廓。第二条用于独立核对从工程读回的位置。读回对象须恰有三个字段，unit 为 um，input_sha256 为初排时固定的约束摘要，points 为全部位号到原点坐标的映射。禁止用初排结果冒充实测。核对会重新计算期望坐标，报告不同的位号和实测外廓。夹具或人工变更造成的合法位置差异也要逐件复核。

一致但待评审退出 5，位置不同退出 1。摘要不符、字段错误、矩形冲突或无法排下退出 2。锁定、越界或间距失败时不产生可用布局。核清输入、更正约束后重新预览。命令不改写或布通 PCB。板边、禁放区、封装、器件身份、旋转、焊盘网表和原生规则仍需与实际工程独立核对。
