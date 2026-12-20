# 在本机用铜契对话出图

首版面向新建的单页接口原理图。扩展和浏览器共用一个会话。输入原话、补充关键条件、核对选型和端子、批准查库，再审阅逐脚预览。只有点击创建本次副本才允许写入。保存关闭后重新打开，比较独立逐脚预期、封装、导线和原生规则。原工程不参与写入。结果始终待人工审图，不可用于制造。

本版本只处理已有模块支持的接口。确认电源和逻辑电平、模块电流分配、连接器引脚顺序以及独立逐脚表，模型不填充这些证据。没有这些输入时停在待补充状态。缺能力、校验失败、过期确认和重复写入均停止。

## 启动与配对

在仓库根目录使用 PowerShell 和 Python 3.11 或更高版本。运行源码和构建扩展只需 Python 标准库。浏览器可以单独试用对话。真实查库和出图还需要本机嘉立创 EDA 专业版，实测为 Windows 半离线模式 4.1.128。确认 `lceda-pro.exe` 在 PATH 中并已连接客户端。

1. 双击 [Start-CopperPact.cmd](../Start-CopperPact.cmd)，保持窗口打开。它启用 EDA 确认按钮，并将模型请求上限设为三次。默认选择本地规则，启动不会调用模型或写工程。
2. 要在 EDA 内使用，先按下方命令构建扩展。在「高级 → 扩展管理器 → 已安装」导入生成的 `dist/copperpact_v0.1.0.eext`。核对扩展来源后，在铜契的「配置」页自行开启「显示在顶部菜单」及「允许外部交互」。后者允许扩展发出请求，请仅对可信扩展开启。
3. 从「铜契 → 打开设计助手」进入，或直接在浏览器打开 [本机助手](http://127.0.0.1:47631/)。输入启动窗口里本次的配对码。拥有配对码的本机客户端能操作同一个会话，请勿分享。
4. 发送原话，按提示补充。Enter 发送，Shift + Enter 换行。选择 Codex 时需要本机已用 ChatGPT 登录的 Codex CLI。每次发送会将本轮及此前的用户原话交给模型，可能消耗额度。工程附件、逐脚表、查库报告和图纸不随请求发送。请勿在对话里粘贴秘密。

```powershell
python -B -X utf8 -S extension/build.py
```

构建成功退出码为 0，打印扩展文件名。要手动启动，以下命令任选其一。第一条只使用本地规则，禁用真实 EDA。第二条允许从界面确认 EDA 操作，显式载入示例约束。第三条与启动脚本等价。安装 Python 包后也可以用 `copperpact-agent` 接同样的参数。

```powershell
python -B -X utf8 -S -m copperpact.agent_server
python -B -X utf8 -S -m copperpact.agent_server --eda --constraints examples/agent/serial.json
python -B -X utf8 -S -m copperpact.agent_server --eda --codex-calls 3
```

服务仅监听 `127.0.0.1:47631`。仅需离线预览时，可在第一条命令后加 `--symbols` 和一份包含符号几何的查库报告路径。可重复传入多份。报告必须覆盖全部器件，使用已有报告时不再实时补查。启用 EDA 后，即使用了离线报告，实际生成仍要逐一核对库对象和引脚位置。

## 复现一次对话

以下为验证输入，可以使用本地规则完成。工程约束未预载时，点击「＋ 工程约束」选择 [serial.json](../examples/agent/serial.json)。也可以先对话，收到补充约束提示后再选文件。

> 帮我画一张 USB 转 RS485 原理图。

助手应追问供电、双工、隔离、最高速率、方向控制和终端。模型可能提出额外问题，按实际要求回答。

> USB 供电，两线半双工，无隔离，最高 57600 bps，自动方向控制，外部终端电阻。

1. 选型卡应显示电源与逻辑电压均为 5000 mV、分配 130 mA、可用 180 mA。电流是输入的分配值，实际功耗仍需核实。
2. 核对 J1 从 1 脚开始为 VBUS、D−、D+、GND，J2 为 A、B。点击「允许临时工程查库并预览」后，程序经 CLI 在独立临时工程查询五种器件。预期得到 7 个器件、30 个引脚。预览是按实测几何生成的示意图，点击可放大。展开「查看逐脚连接及依据」，核对料号、引脚功能与网络。
3. 仅在核对无误时点击「确认并新建 EDA 副本」。引擎按本次预览创建原生工程，保存、关闭并重开。成功后点「查看原生图」。本机输出在 `runs/drawing-*/`，包括 `Circuit/Circuit.eprj3`、`sheet.png`、`observed.json` 和 `report.json`。先复制整个 `Circuit` 文件夹再编辑，保留核验版。
4. 实测对照为引脚、器件绑定、导线和原生 DRC 差异均为 0，`observation_identity` 为 `matched`，`release_allowed` 仍为 `false`。此结果限于该图的重开核验，不覆盖电气裕量、功能仿真、PCB、生产或实板测试。

## 换成自己的输入

工程约束用 UTF-8 JSON，界面文件上限为 480000 字节。示例不会自动载入。改设计时请从独立器件资料和接口约定重新建立核对表，勿直接把生成的连线当作参考答案。

| 字段 | 填写要求 |
| --- | --- |
| `schema`、`name` | 使用 `copperpact.constraints.v1` 和项目名 |
| `parameters` | 电源、逻辑电平以 mV 表示，可用电流和各模块分配以 mA 表示。另列实际占用的控制资源，见[接口方案](plan.md) |
| `connectors` | 按 J1、J2 等顺序列商城编号 `code` 和从 1 脚起的逻辑端口 `ports` |
| `reference.source` | 独立核对表的版本、资料和针序依据 |
| `reference.pins` | 按位号列数组，第一项为商城编号，随后按脚号列网络名。明确不连接的脚用 JSON 的 `null` |

当前支持部分 USB、UART、RS485 模块组合。隔离电源、额外控制电路、超出器件范围的速率和旧工程改版等需求可能被阻止。请核对原因，勿为通过检查删除必要条件。更多审图依据见[原理图规范](schematic-standard.md)。

## 中断和恢复

- 配对失败时，检查端口、扩展权限和本次配对码。重启引擎会更换配对码并清空内存对话。若扩展无法连接，可先用本机浏览器。不要重复启动多个实例。
- 「刷新」重新读取当前进度。断开连接不会取消任务。写入中断先核对输出目录，失败副本留作排查。确认仅限当前预览且只能消费一次，断线后不要直接重发。
- 更换约束或追加需求会取消旧确认。「新对话」会清空需求与工程约束，保留本进程的模型剩余额度，不删除已生成的文件。每个对话至多 8 条用户消息，每条上限 2000 字符。模型失败也计入上限，没有自动重试。
- 空闲时在启动窗口按 Ctrl+C 退出，正常退出码为 0。遇到无效命令参数时退出码为 2。若启动失败，先检查 Python、端口占用和传入文件。模型与 EDA 任务的结果见对话及输出报告，独立于服务进程的退出码。

## 开发验证

在仓库根目录运行下列离线检查，成功时退出码均为 0。安装测试另需本地已有 pip 和符合 [pyproject.toml](../pyproject.toml) 要求的 setuptools。

```powershell
python -B -X utf8 -S -m unittest discover -s tests -p test_assistant.py -v
python -B -X utf8 -m unittest regression.test_install
```

测试覆盖替换上游接口、速率变化、反接端子、重复提交、失效确认、权限边界和安装包内容。离线检查不代表 EDA 接入成功。扩展入口和窗口分别参考官方的 [扩展配置](https://prodocs.lceda.cn/cn/api/guide/extension-json.html)和[内联框架](https://prodocs.lceda.cn/cn/api/guide/inline-frame.html)，本机连接使用 [SYS_ClientUrl.request](https://prodocs.lceda.cn/cn/api/reference/pro-api.sys_clienturl.request.html)。
