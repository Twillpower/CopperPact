# 第一次用 CopperPact

你将核对一个功率上限，试着给通信板补充条件，再预览一张原理图。只需要 Python 3.11 或更高版本。下载源码后可断网，不用安装第三方包、启动 EDA 或连接硬件。

## 1. 打开源码目录

在 [GitHub 首页](https://github.com/Twillpower/CopperPact) 选择 **Code → Download ZIP**，解压并进入包含 `README.md`、`copperpact` 和 `examples` 的目录。也可以用 Git 获取源码。

```powershell
git clone https://github.com/Twillpower/CopperPact.git
Set-Location -LiteralPath CopperPact
git rev-parse --short HEAD
```

已下载源码的读者从这里开始。下面使用 PowerShell 7。若本机的 Python 命令是 `py -3` 或 `python3`，把后续命令中的 `python` 一并替换。

```powershell
python --version
python -B -X utf8 -S -m copperpact --version
python -B -X utf8 -S -m copperpact --help
```

每条命令结束后，可立即用 `$LASTEXITCODE` 查看退出码。Bash 和 zsh 用 `echo $?`，Windows 命令提示符用 `echo %ERRORLEVEL%`。

## 2. 同一台电源，试两种持续电流

假设端电压为 24 V，功率级上限为 30 W。让程序分别计算 2 A 和 1 A，再去掉端电压。

```powershell
python -B -X utf8 -S -m copperpact power --voltage 24V --current 2A --limit 30W
$LASTEXITCODE
python -B -X utf8 -S -m copperpact power --voltage 24V --current 1A --limit 30W
$LASTEXITCODE
python -B -X utf8 -S -m copperpact power --current 2A --limit 30W
$LASTEXITCODE
```

| 输入 | 预期结果 | 退出码 |
|---|---|---|
| 24 V、2 A | 需要 48 W，超出 18 W，拒绝 | 1 |
| 24 V、1 A | 需要 24 W，余量 6 W，通过功率初筛 | 0 |
| 只给 2 A 和上限 | 追问工作电压 | 3 |

`--limit` 需要明确给出。加上 `--max-voltage 26.4V` 可同时核算该电流下的最高端电压工况。初筛不验证真实器件的散热、保护或额定性能。

## 3. 让程序追问缺失条件

```powershell
python -B -X utf8 -S -m copperpact wish 'USB 转 RS485' --reply 'USB 供电，两线半双工，无隔离'
$LASTEXITCODE
```

预期退出 3，先问最高通信速率。加 `--json` 可以看到全部问题和原话摘录。要比较两种速率下的选型，继续看[模块方案与比较](plan.md)。

如果希望稍后再答，可显式保存需求。下面的示例在新的 `runs` 子目录写入包含原话的 `intent.json`。将终端显示的文件路径粘贴到提示中。

```powershell
$first = python -B -X utf8 -S -m copperpact wish 'USB 转 RS485' --project bench7 --name '串口板' --save --json | ConvertFrom-Json
$file = Read-Host '刚才输出的 intent.json 路径'
python -B -X utf8 -S -m copperpact wish --resume $file --project bench7 --revision $first.revision --reply 'USB 供电，两线半双工，无隔离' --json
```

续答会核对项目 ID 和完整需求摘要。这里未再次加 `--save`，所以新回答只显示在终端。需要重新核对原记录时执行 `python -B -X utf8 -S -m copperpact wish --replay $file`。

随仓库提供的[超限记录](../examples/p1/conflict.json)是旧格式。用下面的命令显式导入，预期仍为退出 1、超出 18 W。导入只读原文件。

```powershell
python -B -X utf8 -S -m copperpact wish --import-v1 examples/p1/conflict.json
```

## 4. 离线预览通信图

```powershell
$bus = @('examples/r3/bus.json', '--expected', 'examples/r3/bus.expected.json', '--library', 'examples/r3/library.json')
$preview = python -B -X utf8 -S -m copperpact draw @bus --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5) { throw '未得到待审预览' }
$preview.status
$preview.page.style
$preview.changes.field.pins
$preview.checks.design_reference.Count
```

预期依次看到 `review_required`、`functional.v1`、端子 J2 的两个网络 `RS485.A` 和 `RS485.B`，以及差异数 `0`。你可以打开[独立预期](../examples/r3/bus.expected.json)找到 J2，亲自核对脚序。这里没有传符号几何，`routes` 为空，也不会生成原生工程或 PNG。

继续看[原理图教程](schematic.md)，可试电子负载子电路、准备符号几何报告，或在确认后生成可编辑工程。

## 退出码怎么读

| 退出码 | 含义 | 下一步 |
|---|---|---|
| 0 | 命令正常完成，或所列数值通过初筛 | 核对范围及未验证项 |
| 1 | 要求冲突，或图纸核对发现差异 | 查看超限数值、接线差异或原生违规 |
| 2 | 输入格式、版本、项目身份或摘要不符 | 检查单位、文件、参数及报告来源 |
| 3 | 还缺信息 | 阅读 `questions`，补充实际条件 |
| 4 | 文件、工具或客户端操作失败 | 保留错误提示，检查权限、环境与客户端连接 |
| 5 | 已得到待审方案、预览或核验结果 | 查看 `mode` 与 `checks`，区分预览、离线核验和真实工程 |
| 6 | 当前入口没有对应能力 | 查看 `gaps`，核对所用命令及适用范围 |

上表针对 `python -m copperpact` 主入口。查库工具 `python -m copperpact.library` 单独用 5 表示结果不完整。旧版 [`tools.preview`、`design` 与 `schematic` 的试跑方法](https://github.com/Twillpower/CopperPact/blob/b41940b/README.md)适用于对应历史版本。

## 可选的 Codex 需求分析

只有在已登录 Codex CLI、愿意发送本次原话和追加回答并接受可能的额度消耗时，再运行下面的命令。请使用可分享的内容。模型提供摘录和追问，仍需你确认接口方向、数值和遗漏的条件。

```powershell
python -B -X utf8 -S -m copperpact wish --codex '做一块 USB 转 RS485 通信板' --json
```

## 需要帮助

如果找不到模块，请确认当前目录是仓库根目录。结果与教程不同时，请记录源码版本、系统、Python 版本、复现命令、退出码和脱敏输出。[反馈体验](https://github.com/Twillpower/CopperPact/issues/new?template=01-trial.yml) · [报告问题](https://github.com/Twillpower/CopperPact/issues/new?template=02-bug.yml) · [提出建议](https://github.com/Twillpower/CopperPact/issues/new?template=03-feature.yml)。公开反馈请移除凭据、个人路径、原始会话与客户工程。
