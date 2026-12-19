# 原理图预览、生成与局部改版

从仓库根目录执行，使用 PowerShell 7 和 Python 3.11+。前两节只读取随仓库提供的 JSON。**真实查库、创建工程、回读手改和写入改版**会使用嘉立创 EDA 专业版，请在有权操作本机与对应工程时单独执行。

## 离线预览两张原理图

```powershell
foreach ($case in @('bus', 'load')) {
    $files = @("examples/r3/$case.json", '--expected', "examples/r3/$case.expected.json", '--library', 'examples/r3/library.json')
    $preview = python -B -X utf8 -S -m copperpact draw @files --json | ConvertFrom-Json
    if ($LASTEXITCODE -ne 5) { throw "请检查 $case 的输入" }
    $parts = @($preview.changes.psobject.Properties.Value)
    $pins = ($parts | ForEach-Object { $_.pins.Count } | Measure-Object -Sum).Sum
    [pscustomobject]@{ Case=$case; Parts=$parts.Count; Pins=$pins; Frames=$preview.page.frames.Count; State=$preview.status }
}
```

| 输入 | 预期器件数 | 引脚数 | 功能区 | 重点核对 |
|---|---:|---:|---:|---|
| [通信接口](../examples/r3/bus.json) | 7 | 30 | 2 | USB 差分脚、发送使能、RS485 的 A/B 顺序与两个明确未接脚 |
| [电子负载子电路](../examples/r3/load.json) | 21 | 55 | 4 | 设流、运放反馈、栅极驱动和分流回路 |

两例都应显示 `review_required`。此时 `mode` 为 `preview`，`page.style` 为 `functional.v1`，按脚数估算器件空间，`routes` 为空。此命令不会生成图片、连接客户端或执行 DRC。

## 三份文件如何配合

- **设计输入**可用 `copperpact.layout.v2`。它把[模块请求](plan.md)放在 `planning` 中，用 `placement` 将器件键对应到位号，`boundary` 指定连接器位号、商城编号和按脚号排序的外部端口。也可以像负载图一样，用 `copperpact.sheet.v2` 明确列出 `parts`、`nets` 和 `nc`。
- **独立预期**列出每个位号对应的商城编号与逐脚网络，明确未连接的脚用 `null`。可对照[通信图预期](../examples/r3/bus.expected.json)与[负载图预期](../examples/r3/load.expected.json)。请按设计意图独立核对，避免把生成结果抄回预期掩盖错接。
- **[器件库绑定](../examples/r3/library.json)**给出器件、封装身份及按脚号排列的引脚名称。实测符号外形和引脚坐标另由 `--symbols` 提供。

`layout.sections` 可指定功能标题和器件阅读顺序，`rails` 声明电源与参考地，`rotation` 指定方向。每页支持 1 至 64 个单部件器件，自动布局每件最多 12 脚。超出单页空间时需要重新划分。

## 可选的真实查库

在 Windows 上启动嘉立创 EDA 专业版，使用半离线模式，确认系统库可用、`lceda-pro.exe` 可从当前终端找到、客户端与 CLI 已连接且版本匹配。已有相应几何报告的读者可跳过查询。

下面默认查通信图。若要查负载图，将 `$case` 改成 `'load'`。每批最多 16 个互异编号，查库会使用独立的临时工程。仅在确认允许查库后执行。

```powershell
$case = 'bus'
$symbols = Join-Path 'runs' ('symbols-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $symbols | Out-Null
$rows = python -B -X utf8 -S -m copperpact.library C124378 C8465 C99652 C2671345 C1591 C124379 C25810 C21190 C25805 C25804 C5118858 C124376
if ($LASTEXITCODE -ne 0) { throw '第一批查询未完成' }
$rows | Out-File -FilePath "$symbols/one.json" -Encoding utf8 -NoClobber
if ($case -eq 'load') {
    $rows = python -B -X utf8 -S -m copperpact.library C22775 C17900 C27515 C19229 C53562 C2099 C3290688 C2994645
    if ($LASTEXITCODE -ne 0) { throw '第二批查询未完成' }
    $rows | Out-File -FilePath "$symbols/two.json" -Encoding utf8 -NoClobber
}
```

## 按符号几何预览

这一步可断网执行。复用上一步的 `$case`、`$symbols`。若使用已有报告，将这两个变量设为对应案例名和报告目录，并按实际文件名调整路径。

```powershell
$drawArgs = @("examples/r3/$case.json", '--expected', "examples/r3/$case.expected.json", '--library', 'examples/r3/library.json', '--symbols', "$symbols/one.json")
if ($case -eq 'load') { $drawArgs += @('--symbols', "$symbols/two.json") }
$preview = python -B -X utf8 -S -m copperpact draw @drawArgs --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5 -or $preview.page.style -ne 'functional.v3') { throw '请检查符号几何和预览结果' }
$preview.page.frames | ConvertTo-Json -Depth 8
$preview.changes | ConvertTo-Json -Depth 10
$preview.routes | ConvertTo-Json -Depth 10
$preview.input_sha256
```

请检查分区、器件方向、引脚、网名和分支。程序根据实测符号安排器件和线路，T 接点需要明确分段。同区信号、跨区网标、电源旗标和未连接标记都需要对照图纸复核。文字宽度按估算处理。

## 确认后生成独立工程

确认上一步展示的输入和结果后，在同一终端保留原有 `$drawArgs`。下段命令会操作真实客户端，创建本地工程、保存、关闭并重开核对。仅在同意本次创建时输入完整摘要。

```powershell
$approval = Read-Host '确认创建这张图后，粘贴预览中的完整 input_sha256'
if (-not $approval -or $approval -cne $preview.input_sha256) { throw '输入摘要不符' }
$run = python -B -X utf8 -S -m copperpact draw @drawArgs --approve $approval --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5 -or -not $run.consistent) { throw '请保留本次记录并检查差异' }
$run.folder
$run.checks | ConvertTo-Json -Depth 10
```

在返回目录内，`Circuit/Circuit.eprj3` 是可编辑工程，`sheet.png` 是重开导出的预览。请同时保留 `drawing.json`、`receipt.json`、`observed.json`、`report.json` 和原生工程目录。逐脚核对、封装映射和原生 DRC 都可在核验报告中查看。退出 5 仍表示待审。

需要离线复算同次回读时，使用相同输入和几何报告。

```powershell
python -B -X utf8 -S -m copperpact draw @drawArgs --observed "$($run.folder)/observed.json" --json
```

这条命令检查已有记录，不会重新打开 EDA 或刷新 DRC。

## 保留手改并移动器件

以下以本工具生成、重开一致的 `functional.v3` 通信图为例。工程需要关闭且保留完整目录。先把上一节返回的运行目录作为基线。没有手改时，当前版可直接使用基线。

```powershell
$base = $run.folder
$current = $base
```

**有手改时**，保留基线，将整个基线目录复制到仓库 `runs` 下新的 `drawing-...` 目录，后缀使用小写字母、数字、连字符或下划线。只在副本内编辑，保存并关闭。确认允许操作客户端后执行 `capture`。它会从手改存档再建一个独立副本进行回读。

```powershell
$manual = Read-Host '手改副本的 runs/drawing-... 目录'
$captured = python -B -X utf8 -S -m copperpact capture $manual --real-eda --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5 -or -not $captured.consistent) { throw '手改版回读需要复核' }
$current = $captured.folder
```

接下来离线检查锁定证据，读取当前图中的稳定器件键及坐标。

```powershell
python -B -X utf8 -S -m copperpact locks $current --json
$sheet = Get-Content -LiteralPath "$current/drawing.json" -Raw -Encoding utf8 | ConvertFrom-Json
$sheet.project_id
$sheet.parts.field
```

下面演示把 `field` 对应的 J2 沿 Y 轴负方向平移 10 个坐标单位，保护 `line` 对应的收发器。坐标单位为 10 mil，目标用绝对坐标，增量须为 5 的整数倍。若手改涉及目标、线组或锁定对象，程序可能拒绝此次移动。

```powershell
if ($sheet.project_id -ne 'bus-link' -or $sheet.parts.field.ref -ne 'J2') { throw '请选择通信图' }
$x, $y = $sheet.parts.field.at
$change = Join-Path 'runs' ('move-' + [guid]::NewGuid().ToString('N') + '.json')
@{
    schema = 'copperpact.moves.v1'
    project_id = $sheet.project_id
    attempt = 1
    allow = @('field')
    locked = @('line')
    moves = @{ field = @($x, ($y - 10)) }
} | ConvertTo-Json -Depth 8 | Out-File -FilePath $change -Encoding utf8 -NoClobber
$moveArgs = @($base, $current, $change)
$proposal = python -B -X utf8 -S -m copperpact revise @moveArgs --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 5) { throw '请检查改动范围和锁定状态' }
$proposal | ConvertTo-Json -Depth 15
```

- `allow` 列出可移动的器件键，`locked` 保护器件。若需要固定导线，用 `locked_wires` 列出当前回读中的线组 ID。`attempt` 表示修正轮次，取值 1 至 3。
- `require_known_locks` 设为 `true` 可要求明确的原生锁定证据。缺省字段不能证明已解锁。默认固定网标，只有允许符合条件的网标随动时才设置 `follow_labels` 为 `true`。
- 查看 `manual_edits`、`protected`、`moves` 和 `quality`。确认手调文字、线路、接点、目标位置和影响范围。工具只支持能核对身份与归属的局部平移，不支持任意增删或跨组改接。

确认允许在新副本执行此次修改后，粘贴该提案的完整 `approval`。这一步会使用真实客户端。

```powershell
$token = Read-Host '确认修改副本后，粘贴完整 approval'
if (-not $token -or $token -cne $proposal.approval) { throw '改版摘要不符' }
python -B -X utf8 -S -m copperpact revise @moveArgs --approve $token --json
```

输入或工程改变后须重新预览。若中途失败，请保留现场并回到上一次核验一致的存档。缺少完整报告的改版副本不能用于接续。最后请打开本次 PNG，核对关键线路、文字遮挡和相邻器件。以上检查只针对原理图，不构成 PCB、整机或制造验收。

[首次体验与退出码](try.md) · [模块方案](plan.md) · [旧版原理图命令](https://github.com/Twillpower/CopperPact/blob/b41940b/README.md)
