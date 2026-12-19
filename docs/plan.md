# 比较两套接口方案

一块控制器已有 UART，希望接入两线半双工 RS485。把最高速率从 250 kbps 提到 1 Mbps，收发器需不需要更换？下面用同一项目的两份输入做比较。全程离线，不需要 EDA 或模型。

## 准备两份输入

在仓库根目录用 PowerShell 7 逐段执行。示例使用 3.3 V 外部供电和同电平逻辑，发送使能为高电平有效。电流分配、资源名称是本次输入，实际设计需自行核实。

```powershell
$folder = Join-Path 'runs' ('compare-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $folder | Out-Null
$slow = Join-Path $folder 'slow.json'
$fast = Join-Path $folder 'fast.json'
$job = @'
{
  "schema": "copperpact.planning.v1",
  "request": {
    "schema": "copperpact.request.v2",
    "project_id": "serial",
    "name": "接口评审",
    "turns": ["已有 UART 转 RS485，外部供电，两线半双工，无隔离，250 kbps，硬件方向控制，外部终端电阻"]
  },
  "parameters": {
    "mv": 3300,
    "logic_mv": 3300,
    "available_ma": 150,
    "allocations_ma": {"line": 80},
    "resources": {"tx": "TX1", "rx": "RX1", "enable": "DIR1"}
  }
}
'@
$job | Out-File -FilePath $slow -Encoding utf8 -NoClobber
$job.Replace('250 kbps', '1 Mbps') | Out-File -FilePath $fast -Encoding utf8 -NoClobber
```

两份文件只在速率上有区别。也可以用完整的 `copperpact.intent.v2` 需求报告作为 `request`。要调整已保存的需求，先更新原话并生成新记录，直接改旧报告的结论会导致复算失败。

## 生成并复算报告

```powershell
$old = Join-Path $folder 'slow-plan.json'
$new = Join-Path $folder 'fast-plan.json'
python -B -X utf8 -S -m copperpact plan $slow --json | Out-File -FilePath $old -Encoding utf8 -NoClobber
if ($LASTEXITCODE -ne 5) { throw '请检查低速方案' }
python -B -X utf8 -S -m copperpact plan $fast --json | Out-File -FilePath $new -Encoding utf8 -NoClobber
if ($LASTEXITCODE -ne 5) { throw '请检查高速方案' }
python -B -X utf8 -S -m copperpact preview $old
$difference = python -B -X utf8 -S -m copperpact compare $old $new --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5) { throw '请检查项目和报告版本' }
$difference.parameters.rate_bps
$difference.changed
$difference.retained
```

这四条 CopperPact 命令预期均退出 **5**。两份报告里的 `selected.line` 应分别为 `C2671345` 与 `C2671361`。对比结果的 `changed` 仅含 `line`，`retained` 列出 7 个端点集合未变的网络。两种方案的分配余量都是 70 mA。它反映输入的分配预算，实际耗流仍需查证。

`preview` 会按报告中的输入重新计算。`compare` 会复算两份报告，再检查项目 ID，给出器件与端点差异。它不会修改工程。如果希望由工具自动分目录保存，也可运行 `python -B -X utf8 -S -m copperpact plan $slow --json --save`，用标准错误流打印的 `plan.json` 路径进行复核。

## 试一个不支持的条件

```powershell
$isolated = Join-Path $folder 'isolated.json'
$job.Replace('无隔离', '需要隔离') | Out-File -FilePath $isolated -Encoding utf8 -NoClobber
$blocked = python -B -X utf8 -S -m copperpact plan $isolated --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 6) { throw '请检查隔离能力缺口' }
$blocked.gaps
$null -eq $blocked.circuit
```

应看到 `data_isolation` 和 `isolated_power`，电路为空。隔离版本需要同时解决信号与供电两侧的问题。

## 换成自己的输入

| 字段 | 作用 |
|---|---|
| `request.turns` | 按时间顺序给出原话和回答。写明上游转下游、供电、最高串行速率、方向控制及隔离要求。RS485 还需双工方式和终端配置 |
| `mv`、`logic_mv` | 供电和逻辑电平，单位 mV。当前仅支持同标称电压的单电源域 |
| `available_ma`、`allocations_ma` | 单位 mA，使用正整数。按所选模块分配，避免漏填或多填 |
| `resources` | UART 上游需要互不冲突的 `tx`、`rx`、`enable`。USB 上游用空对象，并声明 USB 供电和自动方向 |
| `choices`、`prefer` | 可指定模块的商城编号。默认按速率适配，`cost` 要求可比的价格证据 |
| `quotes` | 按商城编号给出 `unit_fen`、`currency`、`quantity`、`date`、`source`，分别为单价整分、CNY、数量、YYYY-MM-DD、来源。仅按用量完全匹配的报价计算，缺价时总额可能为空 |

当前有 USB → UART 的 `bridge`、UART → RS485 的 `line`，也可串联。比如[通信图输入](../examples/r3/bus.json)中的 `planning` 就是一份双模块请求。取出这一段即可独立运行 `plan`。

```powershell
$both = Join-Path $folder 'usb-bus.json'
$inputData = Get-Content -LiteralPath examples/r3/bus.json -Raw -Encoding utf8 | ConvertFrom-Json
$inputData.planning | ConvertTo-Json -Depth 20 | Out-File -FilePath $both -Encoding utf8 -NoClobber
python -B -X utf8 -S -m copperpact plan $both
```

方案仅包含模块级电路和检查结果。整板预算、额外功率条件、已有工程改动等请求可能需要补充条件或超出支持范围。要画图，还需指定连接器、位号、器件库绑定与独立逐脚预期，见[原理图教程](schematic.md)。[首次体验](try.md)列出全部退出码。
