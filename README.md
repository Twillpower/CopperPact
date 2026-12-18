# CopperPact 铜契 · 许愿式硬件设计与改版助手

面向嘉立创 EDA 专业版的许愿式硬件设计与改版助手。首个案例 **LoadLab 30** 用一块可编程直流电子负载验证从需求生成、手工调整到增量改版的全过程。

**已通过 AI Agent 赛道立项审核。** 当前支持用 Codex 理解中文需求、追问缺项，再由 T15 逐档核算持续功率。已用现有 ChatGPT 登录完成 5 次合成请求实测，36 项离线测试通过。自动生成电路、真实 EDA 工程交付与硬件额定值均待验证。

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

许可证尚未选定，公开交付前将明确说明软件、硬件和文档的授权及第三方依赖。

#嘉立创EDA AI生态热身赛
