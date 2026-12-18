<img src="docs/assets/mark.svg" width="76" alt="CopperPact 标识">

# CopperPact 铜契 · 许愿式硬件设计与改版助手

> “保留我的 30 W 功率级，让电子负载在 24 V 下持续吸收 2 A。”

CopperPact 会算出需要 **48 W**，指出超出 **18 W**，保留原要求并停止变更。即使电路通过原生 DRC，它还会逐脚检查接线是否符合设计意图。

[首次体验](docs/try.md) · [真实原理图](#真实原理图) · [Codex 许愿](#先试一次许愿) · [验收进度](docs/acceptance.md) · [版本记录](CHANGELOG.md) · [参与贡献](CONTRIBUTING.md) · [授权](LICENSING.md)

![离线演示，先拒绝超功率请求，再以独立案例发现反馈脚错连](docs/assets/demo.gif)

## 离线验证

第一次使用请从[下载与试跑教程](docs/try.md)开始。试过之后可以[反馈体验](https://github.com/Twillpower/CopperPact/issues/new?template=01-trial.yml)、[报告问题](https://github.com/Twillpower/CopperPact/issues/new?template=02-bug.yml)或[提出建议](https://github.com/Twillpower/CopperPact/issues/new?template=03-feature.yml)。

在仓库根目录运行，使用 Python 3.11+ 和 PowerShell。无需安装依赖、登录模型或启动 EDA。

```powershell
python -B -X utf8 -S -m copperpact wish --replay examples/p1/conflict.json
if ($LASTEXITCODE -ne 1) { throw 'expected power conflict' }
python -B -X utf8 -S -m tools.preview
if ($LASTEXITCODE) { throw 'inspect preview' }
```

第一条命令重放固定提案，退出 1 表示拒绝超限。第二条用[已公开的连接表](hardware/loadlab30/connections.json)复查 21 个器件、55 个引脚和 16 个网络，在内存中交换 U1 的两脚并确认程序拒绝，还会检查两份 CLI 示例的状态。全部符合预期时退出 0。详见[快照与演示复现](docs/preview.md)。

## 真实原理图

[![LoadLab 30 功率输入与恒流反馈原理图，六个功能分区](docs/assets/power-layout.png)](docs/assets/power-layout.png)

上排从辅助输入读到恒流反馈，下排为端电压采样、输入保护与功率级。可对照[原始验证快照](docs/assets/power.png)和[分区排版验收记录](docs/layout.md)。离线回放仍使用原始快照。

**为什么多做一次检查？** 在嘉立创 EDA 专业版的独立反例工程中，交换运放反馈输入后原生 DRC 仍为空。[P4 实验](docs/p4.md)用手写预期检查重开后的网络，检出了两个错接点。

| 引脚 | 设计预期 | 故障工程回读 |
|---|---|---|
| U1.5 | I_SET | FB_NEG |
| U1.6 | FB_NEG | I_SET |

**开发预览 · 禁止投板或上电。** 上图为单次验证快照，图纸排版可能随版本变化。独立关断和故障锁存尚未接入。整机、PCB、增量改版、热态性能和额定值待验证。

## 工作流程

![从澄清愿望、核对功率、新建工程到重开后按预期核对引脚](docs/assets/flow.svg)

已通过 AI Agent 赛道立项审核。首个案例为可编程直流电子负载 **LoadLab 30**。当前可用 Codex 澄清中文需求、执行 T15、离线生成设流与保护提案，另可用已确认的示例输入在 EDA 新建原理图片段。已记录 [5 次真实模型请求](docs/p1.md)，使用合成输入。模型提案与设计输入仍需人工衔接。

## 生成恒流反馈与功率输入

正式仓库根目录、Python 3.11+、已启动的半离线嘉立创 EDA 专业版，需能查询系统器件库。两个命令独立新建工程，保留原有图纸。详见 [P4 端点、换料与实测](docs/p4.md)。

```powershell
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage feedback
if ($LASTEXITCODE -ne 5) { throw 'inspect feedback' }
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage power
if ($LASTEXITCODE -ne 5) { throw 'inspect power' }
```

feedback 含 TPA1882-SR 跟随、设流、反馈、补偿与栅极网络。power 增加输入端子、保险、主路防反接、常开继电器、IXTH75N10L2 和 50 mΩ 分流。实测重开 21 件、55 脚、16 网。J4 只预留独立关断驱动接口，尚无故障锁存与主动关栅。补偿、低压余量、保护和热态性能均未实测。退出 5 表示图页连接符合预期、设计待审，禁止投板或上电。

## 生成最小原理图

在正式仓库根目录用 PowerShell 和 Python 3.11+ 执行。先启动嘉立创 EDA 专业版，本机验证版本 4.1.128，半离线模式且系统库可用。命令用公开 C 编号查询器件，新建本地隐藏工程。运行前可先读[原理图范围与反例](docs/fragment.md)。

```powershell
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json
if ($LASTEXITCODE -ne 5) { throw 'inspect schematic' }
```

退出 5 表示已完成片段核对，仍需审查。保留生成的 LoadLab 目录，打开其中的 LoadLab.eprj3。另有 preview.png 与 verification.json。实测 6 个器件、15 个引脚、6 个网络，交换 J1 两个信号即使原生 DRC 通过也会被拦截。片段仅含设流分压、电压取样分压和测试排针，禁止上电。

[P3 静态分析](docs/p3.md)保留原请求，单列 IXTH75N10L2 和六段独立保护提案。在 +5% 设流误差等假设下，5 V / 3 A 建议降至 2.6 A，24 V 档若需覆盖 26.4 V 则建议从 1 A 降至 0.9 A。两项均待确认。没有实测环路和保护动作。

## 先看一份电路草案

在正式仓库根目录用 PowerShell 和 Python 3.11 或更高版本执行。不用登录或联网。

```powershell
python -B -X utf8 -S -m copperpact design examples/p2/bench.json --save
if ($LASTEXITCODE -ne 5) { throw 'inspect draft' }
```

路径显示在标准错误流。**退出 5 表示已生成待审草案**。输出含原话、每档已给定的电压分析、设流与采样、热预算、保护、连接意图、候选和缺价项。5 V / 3 A 即使只需 15 W，最近 DAC 码和当前保护门限也会出现冲突。不要直接据此投板或上电。

可将示例路径替换为下方 wish --save 保存的 requirements.json。加 `--json` 可在标准输出读取结构化结果。1 表示拒绝、2 表示输入无效或需重新核对、3 表示待澄清、4 表示读写失败，这些情况均不保存设计。详见 [P2 逐步复现和资料依据](docs/p2.md)。

## 先试一次许愿

在正式仓库根目录使用 PowerShell 和 Python 3.11 以上版本（含 3.11）。先用手写提案离线演练，看到“超出 18 W”并退出 1 即符合预期。

```powershell
python -B -X utf8 -S -m copperpact wish --replay examples/p1/conflict.json
```

下面两条 `--codex` 命令会分别发送原话和所列回答，使用已登录的 Codex CLI，可能消耗账号额度。请只输入可发送的内容。不需要另配 API Key。每条命令独立运行，第一条会追问每档持续电流。读完问题后再按实际需求补充第二条回答。

```powershell
$wish = '我想做一块电子负载，平时测 5V、12V、24V 电源，最大电流 3A，希望预算 180 元，要求电脑控制。'
python -B -X utf8 -S -m copperpact wish --codex $wish --save
$LASTEXITCODE
$reply = '确认各档分别持续吸收，5V 时 3A，12V 时 2A，24V 时 1A，使用 LoadLab 30 的 30W 功率级。'
python -B -X utf8 -S -m copperpact wish --codex $wish --reply $reply --save
$LASTEXITCODE
```

样例预期先退出 3，随后算出 15、24、24 W 并退出 0。请对照用户原话核对档位。初筛不验证预算、控制接口和热设计。`--save` 将包含原话的 requirements.json 保存在全新的 runs 子目录，路径显示在标准错误流。用 `--json` 获取结构化输出。复核时将上面的离线文件名换为保存的路径。详见 [P1 操作和实测](docs/p1.md)。

## 两分钟复现 T15

在正式仓库根目录用 PowerShell 和 Python 3.11 或更高版本运行。已实测 Python 3.14.6，源码模式无需安装依赖、模型密钥或 EDA。这里的电流指负载实际需要持续吸收的电流。

```powershell
# 预期退出 1。需要 48 W，超出 18 W，拒绝变更
python -B -X utf8 -S -m copperpact power --voltage 24V --current 2A
$LASTEXITCODE
# 预期退出 0。24 W，余量 6 W，仅通过数值初筛
python -B -X utf8 -S -m copperpact power --voltage 24V --current 1A --json
$LASTEXITCODE
# 预期退出 3。追问电压
python -B -X utf8 -S -m copperpact power --current 2A
$LASTEXITCODE
python -B -X utf8 -S -m unittest discover -s tests -v
```

使用 `--max-voltage 26.4V` 可同时检查最高端电压。格式错误退出 2。命令不会写入 EDA 工程或产生通过文件。初筛不能替代热态安全工作区、散热和保护验证。

## 一次改版要解决什么

> 给我的 5 V、12 V 和 24 V 电源做一块 USB 控制的电子负载。保留我手动调好的输入端子和采样线，再加一个示波器同步输出。

期望工具先核对最大电流、功率、散热和引脚，展示拟改动的器件、网络及费用。在副本中执行确认的变更并重开工程。若用户要求固定 30 W 功率级持续吸收 24 V / 2 A，应指出需要 48 W，停止交付并保留原件。

## 从哪里开始

- [社区开发计划](docs/community.md) · 试用反馈如何进入修复与复验流程

- [P0 架构与环境自检](docs/p0.md) · 入口、目录分工、测试和提交顺序
- [T15 手算、命令与实测](docs/t15.md) · 看懂退出码，按固定提交复跑
- [设计范围与实现路线](docs/design.md) · 哪些由模型提出，哪些由程序和仪器核验
- [目标验收表](docs/acceptance.md) · 预期结果、反例、尚缺的证据
- [立项与交付记录](docs/kickoff.md) · 正式用例与交付材料的核对方法
- [AI 协作与贡献约定](AGENTS.md) · 如何保护工程、复现实验和提交变更

## 查阅项目记录

在安装了 Git 的 PowerShell 中，将当前目录切到本仓库根目录。以下操作只查看资料，不会运行 EDA 或调用模型。

```powershell
git rev-parse --show-toplevel
git status --short --branch
git log --reverse --oneline
Get-Content -LiteralPath 'docs/acceptance.md' -Encoding utf8
```

目前按源码运行，未验证打包安装。以下为整体验收目标，不能用作已验证的电气规格。

| 拟议案例 | 观察重点 |
|---|---|
| T01 从空工程生成 | 能重新打开的原理图、PCB、BOM、制造文件和一致性报告 |
| T02 限流变体 | 硬件限流与配置随目标电流改变 |
| T03 保留手改 | 新增同步输出，端子和锁定区域保持原样 |
| T15 超功率拒绝 | 解释冲突，不改原件，不生成通过标记 |

## 范围与来源

立项准备期间另做过官方 555 呼吸灯练习、坐标比较和其他板型接口探索。本仓库从方案准备开始独立记录，未导入个人实验仓库和练习工程。若复用其中的代码或公开资料，将注明来源、修改、授权和独立验证结果。项目由社区独立开发，与 EDA 厂商无隶属关系。

软件采用 Apache-2.0，原创硬件连接设计采用 CERN-OHL-W-2.0，原创文档和演示采用 CC BY 4.0。详见[授权与署名](LICENSING.md)。

#嘉立创EDA AI生态热身赛
