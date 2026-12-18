# 第一次用 CopperPact

试着回答一个问题。手头有一台 24 V 电源，想让一块 30 W 电子负载持续吸收 2 A，软件应该怎么处理？接下来你会试两种电流，再看程序怎样识别原理图上的反馈错接。

**全程只需电脑。** 安装 Git 和 Python 3.11 或更高版本。下载源码后可以断网，不需要安装第三方 Python 包、调用模型、启动 EDA 或接入硬件。这里验证的是程序判断，不能按案例接线、投板或上电。

## 1. 获取源码，确认版本

在空的工作目录打开 PowerShell 或终端，逐行执行。已有仓库时直接进入仓库根目录，从查看提交号开始。也可在 [GitHub 首页](https://github.com/Twillpower/CopperPact) 选择 Code → Download ZIP，解压后进入含 README.md 和 copperpact 的目录，跳过 Git 命令。

```powershell
git clone https://github.com/Twillpower/CopperPact.git
cd CopperPact
git rev-parse --short HEAD
python --version
python -B -X utf8 -S -m copperpact --version
```

本文已验证的[参考快照](../CHANGELOG.md)显示 `CopperPact 0.1.0`。如果系统的 Python 命令名是 `python3` 或 `py -3`，将下文的 `python` 一并替换。每次运行完一条 Python 命令，立即在 PowerShell 输入 `$LASTEXITCODE` 查看退出码。Bash 或 zsh 使用 `echo $?`，Windows 命令提示符使用 `echo %ERRORLEVEL%`。

## 2. 用原始愿望找出功率冲突

```powershell
python -B -X utf8 -S -m copperpact wish --replay examples/p1/conflict.json
```

[示例文件](../examples/p1/conflict.json)已包含原话和提案。这里重放固定输入，不会把你的话发给模型。

**预期退出 1**，输出中有 `rejected`。24 V × 2 A = 48 W，超过 30 W 上限 18 W。拒绝这个请求说明检查生效。程序没有替你把要求改成 1 A。

## 3. 自己试一个更小的电流

```powershell
python -B -X utf8 -S -m copperpact power --voltage 24V --current 1A
```

**预期退出 0**，需要 24 W，余量 6 W。这里单独核算新的工作点，原有示例没有改变。这个结果只表示功率初筛通过。

再试一次只给电流。

```powershell
python -B -X utf8 -S -m copperpact power --current 2A
```

**预期退出 3**，程序要求补充端电压。只说「2 A」还不能算出功率。

## 4. 看懂待审和错连

下面换用[独立的台架样例](../examples/p2/bench.json)。它与上面的 24 V 单点检查分别运行。

```powershell
python -B -X utf8 -S -m copperpact design examples/p2/bench.json
```

**预期退出 5**，首行提示「电路草案待审查」。这一步只生成供审阅的文字结果。再核验随仓库提供的[连接表](../hardware/loadlab30/connections.json)。

```powershell
python -B -X utf8 -S -m tools.preview
```

**预期退出 0**，有两行摘要。

```text
P4 offline: 21 parts / 55 pins / 16 nets; U1.5 <> U1.6 rejected
T15 rejected (1), bench review_required (5)
```

打开[实际图纸](assets/power-layout.png)的第 03 区，找到 U1 右侧的 5 脚 I_SET 和 6 脚 FB_NEG。程序先核对连接，再在内存里交换两脚，确认交换后会被拒绝。括号内的 1 和 5 对应预期的子任务状态，整体复验成功才返回 0。这里没有重新执行 EDA 的 DRC。

## 5. 如果你的结果不同

| 现象 | 先检查 |
|---|---|
| 找不到 copperpact 或 tools.preview | 当前目录应同时包含 copperpact、tools、examples 三个文件夹。请勿进入内部的 copperpact 子目录 |
| 退出 2 | 对照命令的选项和单位，例如 24V 与 1A，不在数字和单位之间插入空格 |
| 退出 4 或提示文件无法读取 | 确认示例已解压、相对路径存在，使用可读写的普通目录。保存记录遇到问题时查看[版本记录](../CHANGELOG.md) |
| 离线检查报告摘要或网络不同 | 保留当前文件。用另一份全新下载的相同版本做对照，不要直接覆盖原工程或修改预期值 |

跑通后欢迎[分享试用体验](https://github.com/Twillpower/CopperPact/issues/new?template=01-trial.yml)。也可以[报告问题](https://github.com/Twillpower/CopperPact/issues/new?template=02-bug.yml)，附上提交号或下载链接、系统、Python 版本、一条复现命令、退出码及脱敏的输出片段。无需公开自己的工程。

下一步可阅读[真实 Codex 许愿](p1.md)或[嘉立创 EDA 生成与重开](p4.md)。前者会向模型发送输入并可能消耗额度，后者需要已启动的 EDA 与可用器件库。
