<img src="docs/assets/mark.svg" width="76" alt="CopperPact 标识">

# CopperPact 铜契 · 许愿式硬件设计与改版助手

## 在嘉立创 EDA 专业版中使用

1. 使用 [Windows 安装包与自动连接](docs/windows-engine.md)，或按[启动与配对](docs/assistant.md#启动与配对)运行源码版。在「铜契 → 打开设计助手」中选择已有项目或新建项目。可以只读关联本机 `.eprj3`，原工程保持不变。默认使用本地规则，也可选择 [OpenAI · Codex 订阅](docs/assistant.md#模型通道)。
2. 说明需求，按追问点选建议或自己输入，检查后发送。打开[项目文档](docs/project-dialog.md)查看需求、选型依据、设计原则和待确认问题。新对话中可选择要沿用的条件，填入草稿后修改。
3. 分别确认查库和本次绘图计划。在[设计助手中对话和审核](docs/live-dialog.md)，在旁边的专业版窗口看原生图元。单页原理图重开核验通过后，在[PCB 规划对话](docs/board-guide.md)选择推荐或说明尺寸和器件位置，再单独预览和确认[双层 PCB](docs/board-visual.md)。两者默认逐步保存并等待审核，支持连续绘制、暂停、撤销、接管和从项目断点恢复。

需要约束成对信号时，可通过板级 JSON 指定[顶层差分对](docs/board-pair.md)和[底层连续参考铜](docs/board-plane.md)。预览列出平行段、线长差和回流覆盖范围。参考铜由搭接的固定导线组成，改线后需重新规划。几何检查不验证阻抗。标识容易混淆时可用 `silk.clarity` 指定目标脚相对邻脚的最小距离优势。

需要标明首脚或端子网络时，可在板级约束中指定[装配标识](docs/assembly-marks.md)。预览时检查标识与实际焊盘的对应关系，原生导出后逐笔复核顶丝印。

单页原理图保存重开并通过核验后，可在助手中填写板框与工艺，预览[双层 PCB 和制造评审包](docs/board-flow.md)。确认后在独立副本导入元件、布线、重开并检查飞线和规则，导出原生 Gerber、钻孔、BOM 与贴片坐标。支持矩形空板、[方向搜索和分网加宽](docs/board-orientation.md)、[拥挤布局回退和布线重试](docs/dense-board.md)。底贴和[多边形贴片盘](docs/polygon-cam.md)限离线。可预览[副本内封装丝印调整](docs/native-silk.md)，导出后按所选条件复核[阻焊、孔环、丝印和装配](docs/board-process.md)。

从 [本机助手](docs/assistant.md#前台绘制与接管) 确认新建或改图后，可在嘉立创 EDA 专业版的真实图页查看逐件放置和逐条布线。默认暂停。在设计助手内操作，或从原理图菜单「铜契 → 绘制控制」打开小窗。两处均支持继续、单步、暂停、撤销一步、人工接管及保存重开核验。

> “保留我的 30 W 功率级，让电子负载在 24 V 下持续吸收 2 A。”

CopperPact 算出需要 **48 W**，超出上限 **18 W**，会拒绝这项要求。换成接口设计任务，它可以追问缺少的条件，按速率与供电选择模块，再用独立的逐脚连接表核对原理图。

[首次体验](docs/try.md) · [模块选型与比较](docs/plan.md) · [原理图生成与改版](docs/schematic.md) · [多页原理图](docs/folio.md) · [电气约束复核](docs/electrical.md) · [多页手改保护](docs/folio-guard.md) · [版本记录](CHANGELOG.md) · [参与贡献](CONTRIBUTING.md) · [授权](LICENSING.md)

支持[三路共源启动仿真](docs/coupling.md)和[保留手工调整](docs/assistant.md#保留电源图手工调整)。可在新副本平移器件、调整导线和文字，回到对话确认差异，再改接线性稳压支路。

指定三路同步负载阶跃时，使用 [TI 降压宏模型和 ngspice 47](docs/vendor-step.md) 同时检查增载、满载、卸载与恢复。预览列出每路电压范围、输入峰值和模型适配信息。

## Quickstart

在[两路独立稳压](docs/assistant.md#两路独立稳压与功能模块)对话中说明输入范围、两路电压和负载等工作条件。引擎比较已审核系列中的实时料号，核对 TI 产品页、PDF 与 PSpice 模型，通过 ngspice 标称筛查后显示预览。保存重开后，可继续要求增删欠压保护、外部开漏使能和 A 路状态指示灯。每次修改只作用于新副本，保留其余图元。

也可以在嘉立创 EDA 专业版或本机浏览器打开[铜契对话助手](docs/assistant.md)。默认使用本地规则。新对话选择 Codex 后，可直接说明通信接口、供电和速率，按追问补充条件，无需上传工程约束。助手检索器件资料并提出接线方案。核对选型后允许查库，审阅预览后确认新建独立单页工程。

还可直接描述[双输入逻辑模块](docs/assistant.md#新器件与对话改图)。引擎从系统库检索 TI 单门器件，联网读取原厂 PDF，按实测符号生成接线。该入口需要本机 PyMuPDF。重开核验后，可继续在对话中移动单个器件，预览联动导线并另存副本。

用 Codex 设计[可调线性电源](docs/assistant.md#可调电源与功能修改)时，直接说明输入、输出、负载、可用电流、环境温度和容差。引擎从 TI LM317L 系列中核对订货号与封装，读取 PDF 并计算反馈网络。保存重开后，可继续用一句话修改目标电压，在原生副本上替换反馈电阻。仅覆盖单路小电流直流工况。

也可要求[比较 LDO、Buck 和 Boost](docs/assistant.md#比较电源拓扑与仿真)，补充效率目标和稳态纹波上限。对适用的同步 Buck，引擎查库、读取 TI 手册、推算反馈和滤波元件，调用本机 ngspice 检查标称及降额工作点。纹波超限时尝试手册允许的下一档电容。该单路流程的自动仿真和出图限于已适配的 TLV62569 五脚可调型。

[双路电源](docs/assistant.md#双路电源的验收条件)支持 TPS61040 升压和 TLV755P 固定稳压。引擎依据 TI 瞬态仿真选择供电路径和滤波电容，再用共用电源的联合网表核对启动和带载。可在对话里调整高轨电压，或改变输入范围后局部改接 LDO 供电。另有[只读手册工具](docs/assistant.md#独立查阅陌生器件)，用于初查其他固定输出 LDO。结果仅供人工审图。

有器件外廓和机械约束时，先做 [PCB 顶层初排与坐标复核](docs/pcb-place.md)。再按实际焊盘[优化位置和方向](docs/pcb-refine.md)，为选定连接[生成短线与成对过孔](docs/pcb-route.md)，并[检查隔离和制造约束](docs/pcb-rules.md)。这些离线工具不会直接修改工程，仍须核对原生读回、全板连通与工艺。

多层板可先[检查层序、分区和参考面](docs/pcb-stack.md)，再规划[接入电源和地平面的引出线与过孔](docs/pcb-fanout.md)，对剩余连通组[批量布线](docs/pcb-batch.md)。加入新过孔后须重建覆铜，重新核对连续性、工艺及实际飞线。

可以先[规划时钟与成对线路](docs/pcb-coupled.md)，固定这些受约束的铜线后[预留出口并重布允许修改的网络](docs/pcb-reroute.md)，最后[检查电源线局部加宽空间](docs/pcb-widen.md)。还可[按叠层和阻焊预检阻抗截面](docs/pcb-impedance.md)，并[按各段中心距选宽和规划焊盘外围接地](docs/pcb-profile.md)。重布与阻抗预览另需 Node.js 22 或更高版本。

[工艺与回流复核](docs/pcb-fabrication.md)支持逐脚图样比较、局部阻焊开窗和整网退步检查。[参考铜与钢网复核](docs/pcb-cam.md)提供走线覆盖区、分窗、面积比和加工坐标比对工具。

在仓库根目录使用 Python 3.11+ 和 PowerShell。以下命令只用标准库，离线运行，无需模型或 EDA。

```powershell
python -B -X utf8 -S -m copperpact power --voltage 24V --current 2A --limit 30W
if ($LASTEXITCODE -ne 1) { throw '请检查功率冲突' }

$bus = @('examples/r3/bus.json', '--expected', 'examples/r3/bus.expected.json', '--library', 'examples/r3/library.json')
$preview = python -B -X utf8 -S -m copperpact draw @bus --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5) { throw '请检查预览输入' }
$preview.status
$preview.changes.field
```

第一条应拒绝超限。第二条预览 USB 转 RS485 通信图，返回 `review_required`。查看端子 J2 的两脚，顺序应为 `RS485.A`、`RS485.B`。本次只生成待审数据，未写入工程或执行 DRC。退出码及下载步骤见[首次体验](docs/try.md)。

## 从需求到原理图

| 想做什么 | 使用入口 | 可以核对什么 |
|---|---|---|
| 把需求说清楚 | [`wish`、`power`](docs/try.md) | 原话、缺失条件、单位、功率余量和矛盾 |
| 比较两套接口方案 | [`plan`、`preview`、`compare`](docs/plan.md) | USB 到 UART、UART 到半双工 RS485 或两者串联的器件、端口、资源和供电分配 |
| 核对一张图 | [`draw`](docs/schematic.md) | 功能区、位号、逐脚网络和明确未连接的脚。提供符号几何报告后还可预览走线 |
| 保留手改并移动器件 | [`capture`、`locks`、`revise`](docs/schematic.md#保留手改并移动器件) | 已保存的改动、锁定证据、受影响的线组及改版范围 |

设计者需要确认工程条件、连接器引脚和独立预期。普通离线命令不会调用模型。选择 `wish --codex` 会向已登录的 Codex CLI 发送本次原话及回答，可能消耗额度。真实查库、生成和改版需要已就绪的嘉立创 EDA 专业版，写入前请看清对应的对象和预览摘要。

[验证结果与限制](docs/verification.md) · [原理图审图规范](docs/schematic-standard.md) · [硬件交付规范](docs/hardware-delivery.md)

## 为什么还要逐脚检查

[![LoadLab 30 功率输入与恒流反馈原理图，历史分区排版快照](docs/assets/power-layout.png)](docs/assets/power-layout.png)

在 LoadLab 30 的[历史故障实验](https://github.com/Twillpower/CopperPact/blob/b41940b/docs/p4.md)中，运放 U1 的 5、6 脚接反后，原生 DRC 没有报错。独立连接表要求 5 脚接 `I_SET`，6 脚接 `FB_NEG`，复核时仍找出了两个差异。上图为该阶段的图纸快照，当前版本的排版可能不同。

**开发预览，仅供审查。** 原理图改版和从空板新建 PCB 分别核验。已有 PCB 的手改合并、整机保护、热态性能、制造放行和实物尚未完成验收。请勿据此投板或上电。

## 反馈与历史版本

[反馈体验](https://github.com/Twillpower/CopperPact/issues/new?template=01-trial.yml) · [报告问题](https://github.com/Twillpower/CopperPact/issues/new?template=02-bug.yml) · [提出建议](https://github.com/Twillpower/CopperPact/issues/new?template=03-feature.yml)

旧版 [`tools.preview` 离线演示](https://github.com/Twillpower/CopperPact/blob/b41940b/docs/try.md)及 [`design`、`schematic` 教程](https://github.com/Twillpower/CopperPact/blob/b41940b/README.md)请配合对应的[历史源码](https://github.com/Twillpower/CopperPact/tree/b41940b)阅读。当前版本的 `design` 和 `schematic` 只提示入口变更，退出 6。

软件采用 Apache-2.0，原创硬件连接设计采用 CERN-OHL-W-2.0，原创文档和演示采用 CC BY 4.0。详见[授权与署名](LICENSING.md)。CopperPact 由社区独立开发，与 EDA 厂商无隶属关系。

#嘉立创EDA AI生态热身赛
