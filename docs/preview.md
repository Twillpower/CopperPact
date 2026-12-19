# CopperPact 开发预览 · 维护记录

> 历史版本记录。复跑下文请使用 [b41940b 源码](https://github.com/Twillpower/CopperPact/tree/b41940b)或文中指定的提交。当前用法见[首次体验](try.md)。

首个公开候选版本基于 c732b26 的 P4 结果，原有工程片段不做改线。以下记录按本地日期 2026-12-19 编制。只处理本地发布材料，实际 GitHub Actions 结果和远端日期必须等仓库公开提交后再填。

## 验收顺序

1. 软件源文件、工具和测试采用 Apache-2.0。可独立修改的原创硬件连接设计采用 CERN-OHL-W-2.0。原创文档和演示采用 CC BY 4.0。说明第三方和用户输出边界。保留各协议英文原文，核对 Git blob ID。
2. 检查原始 P4 电路图，确认输入、阶段和重开报告。只选用无私有信息的 EDA 原生 PNG。单独公开连接表，禁止复制原始项目、会话、库文件或本机路径。用独立测试比对 21 件、55 个引脚、16 网和两个反馈引脚。
3. 提供原创矢量标识、技术架构图和可重做的 GIF。用已提交用例重放 24 V / 2 A 拒绝及 U1 反馈脚对调反例。区分离线重放与现场 EDA 读数。图中不得把待审设计标成已放行。
4. 首页优先提供可复现的两分钟入口、验证证据、范围和协议。CI 只跑标准库测试及示例，不需模型、凭据、EDA、实板或写入权限。检查工作流结构与离线命令，线上状态只认实际运行记录。
5. 独立导出源码，验证全量测试、示例退出码、媒体来源与文件摘要。失败时保留原始证据并重新生成，不覆盖既有工程，不靠删掉失败测试通过审核。

## 起始检查

从本仓库根目录在 PowerShell 7 运行。开发机为 Windows 11、Git 2.55、Python 3.14.6。源码复跑使用 Python 3.11+。先核对 [P4 记录](p4.md)和[验收范围](acceptance.md)。

```powershell
git rev-parse --show-toplevel
git status --short --branch
git log -3 --oneline
git ls-files
Get-Content README.md,AGENTS.md,docs/design.md,docs/acceptance.md,docs/p4.md -Encoding utf8
git diff --check
```

预期仓库名 CopperPact，首轮起点 c732b26，main 干净。P4 已有重开与错连反例。每一步只暂存所列文件，检查暂存差异，执行独立本地提交。下文的提交命令仅供核对，复现者无需重复提交。若已有本地修改，独立导出到新目录进行验证。

## 01 · 分项授权

新增 [授权说明](../LICENSING.md)与软件署名。英文文本取自 [SPDX license-list-data](https://github.com/spdx/license-list-data/tree/8ef412df51e71cd92dafdf837676973375627222/text)。软件包使用 SPDX 表达式，打包后端最低版本调整为 setuptools 77.0.3。源码运行不需要安装它。以下命令先离线验证，最后一段可联网独立核对来源。

```powershell
git hash-object LICENSE LICENSES/CERN-OHL-W-2.0.txt LICENSES/CC-BY-4.0.txt
python -B -X utf8 -S -m unittest tests.test_entry -q
```

实测依次为 137069b823873b8bcf42979bcf8e9371052d26a2、0f882860afce5f8dea62795cfcd8ee0d422d873b、13ca539f377dc705af32b8d2ce89262298ea2f06。入口 4 项通过。若不符，先核对版本、换行和原文，暂停发布。

```powershell
$rev = '8ef412df51e71cd92dafdf837676973375627222'
foreach ($id in 'Apache-2.0','CERN-OHL-W-2.0','CC-BY-4.0') {
    $src = Invoke-RestMethod "https://api.github.com/repos/spdx/license-list-data/contents/text/$id.txt?ref=$rev"
    $file = if ($id -eq 'Apache-2.0') { 'LICENSE' } else { "LICENSES/$id.txt" }
    if ((git hash-object $file) -ne $src.sha) { throw $id }
}
```

开发提交记录，暂存后执行 P0 的差异检查，复跑不需要重复提交。

```powershell
git add -- LICENSE LICENSES/CERN-OHL-W-2.0.txt LICENSES/CC-BY-4.0.txt NOTICE LICENSING.md pyproject.toml README.md docs/preview.md
git commit -m 'docs: define software hardware and documentation licenses' -- LICENSE LICENSES/CERN-OHL-W-2.0.txt LICENSES/CC-BY-4.0.txt NOTICE LICENSING.md pyproject.toml README.md docs/preview.md
```

## 02 · 固定 P4 样本

公开的是 c732b26 对应的一个已复核实例。原始工程与验证日志留在生成端。连接源见 [connections.json](../hardware/loadlab30/connections.json)，预览见 [power.png](assets/power.png)。由嘉立创 EDA 专业版 4.1.128.eafc08c8 重开导出。原图 2400 × 1711，目检图框、器件、路径与署名，保留厂商标识。以后排版变化不自动替换该快照。

```powershell
python -B -X utf8 -S -m tools.preview
if ($LASTEXITCODE) { throw 'offline replay' }
Get-FileHash examples/p2/bench.json,hardware/loadlab30/connections.json,docs/assets/power.png
```

实测退出 0。输入和图片的 SHA-256 见连接表，表本身为 95e16e9ff6e999ae4d94b475a3ff52b7016cec7827c02dc9a4d2b15cae86f2a8。独立预期匹配 21 件、55 脚、16 网，对调 U1.5 与 U1.6 后拒绝。离线占位字段只供连接检查，不复验库身份或执行 DRC。两个独立 CLI 子进程分别验证待审的 bench 与超功率冲突，预期退出 5 和 1。

仅原维护机可按下列命令重取同一快照。工具先验证原回读报告、输入、图页与图片摘要，再选择位号、料号、值、型号、封装名和引脚。原样复制 PNG，拒绝覆盖不同内容。新机器请按 [P4](p4.md) 独立生成并比对连接关系。不同运行的页面 ID、原始文件摘要和路径可能变化，不能绕开审核直接覆盖基准。

```powershell
Get-FileHash runs/schematic-dt4s9zf3/verification.json,runs/schematic-dt4s9zf3/LoadLab/sch/Schematic1/P1.esch2,runs/schematic-dt4s9zf3/preview.png
python -B -X utf8 -S -m tools.preview --export runs/schematic-dt4s9zf3
if ($LASTEXITCODE) { throw 'inspect original snapshot' }
```

开发提交记录，暂存后执行 P0 的差异检查，复跑不需要重复提交。

```powershell
git add -- .gitattributes tools/preview.py docs/assets/power.png hardware/loadlab30/connections.json docs/preview.md
git commit -m 'feat: publish verified P4 connection source and offline fault replay' -- .gitattributes tools/preview.py docs/assets/power.png hardware/loadlab30/connections.json docs/preview.md
```

## 03 · 演示与图形

[标识](assets/mark.svg)和[流程图](assets/flow.svg)为自包含 SVG。四幕演示把已验证的 T15 案例和独立的 P4 案例分开。DRC 结果来自 [P4 实验记录](p4.md)，动画为手工编排的讲解。生成前自动重放超限、待审、正确接线与错连。PowerShell 7 在 Windows 上调用本机 System.Drawing，需微软雅黑和 Consolas。默认只写入 runs/demo。

```powershell
foreach ($name in 'mark','flow') { ([xml](Get-Content "docs/assets/$name.svg" -Raw)).svg.viewBox }
pwsh -NoProfile -File tools/demo.ps1
if ($LASTEXITCODE) { throw 'demo' }
Get-FileHash runs/demo/demo.gif,docs/assets/demo.gif
Get-ChildItem runs/demo/frame-*.png
```

初次目检后用 `Copy-Item -LiteralPath runs/demo/demo.gif -Destination docs/assets/demo.gif` 纳入发布。更新前请先检查四帧版面和验收结果。实测画布 1024 × 356，每幕 4 秒，循环，共 16 秒。字体或渲染器变化可能改变摘要。初版 SHA-256 为 b207f62a8b34ff8fe474e908706b8ad9e7036444d96f09e1ec52feff2ac4c981。以下为本地另用 Pillow 只读检查时长的可选命令，CI 不依赖它。

```powershell
python -B -X utf8 -c "from PIL import Image,ImageSequence;im=Image.open('docs/assets/demo.gif');print(im.size,im.info.get('loop'),[f.info.get('duration') for f in ImageSequence.Iterator(im)])"
```

开发提交记录，暂存后执行 P0 的差异检查，复跑不需要重复提交。

```powershell
git add -- docs/assets/mark.svg docs/assets/flow.svg docs/assets/demo.gif tools/demo.ps1 docs/preview.md
git commit -m 'docs: illustrate power rejection and feedback mismatch with a replayable demo' -- docs/assets/mark.svg docs/assets/flow.svg docs/assets/demo.gif tools/demo.ps1 docs/preview.md
```

## 04 · 首页与阅读顺序

[首页](../README.md)先展示超功率与错连，再说明实验前提、尚未完成的验证和真实 Codex 调用。保留原有的详细操作及赛事话题。首页离线两条命令已复跑，分别退出 1 与 0。用下列命令检查本地链接、PowerShell 语法和工作区。跳过代码块中的伪链接，例如 PowerShell 的类型转换紧跟圆括号。手工核对页内标题和外链。

```powershell
@'
from pathlib import Path
import re
docs=[*Path('.').glob('*.md'),*Path('docs').glob('*.md')]
for f in docs:
 s=f.read_text(encoding="utf8")
 assert s.count(chr(96)*3)%2==0, f
 s=re.sub(r"(?s)\x60{3}.*?\x60{3}","",s)
 for link in re.findall(r'\]\(([^)]+)\)',s):
  if '://' not in link:
   assert (f.parent/link.split('#')[0]).exists(), (f,link)
print(len(docs),'documents, local links OK')
'@ | python -B -X utf8 -
if ($LASTEXITCODE -ne 0) { throw 'links' }
Get-ChildItem -Path *.md,docs/*.md | ForEach-Object {
    $doc = Get-Content -LiteralPath $_.FullName -Raw -Encoding utf8
    foreach ($block in [regex]::Matches($doc,'(?s)\x60{3}powershell\r?\n(.*?)\r?\n\x60{3}')) {
        $parseErrors=$null
        [void][System.Management.Automation.Language.Parser]::ParseInput($block.Groups[1].Value,[ref]$null,[ref]$parseErrors)
        if ($parseErrors) { throw $parseErrors }
    }
}
git diff --check
git status --short --branch
```

实测 15 份 Markdown 文档的本地链接存在。另有并行排版开发，只暂存本步的两个文件。

开发提交记录，暂存后执行 P0 的差异检查，复跑不需要重复提交。

```powershell
git add -- README.md docs/preview.md
git commit -m 'docs: lead the project homepage with reproducible engineering checks' -- README.md docs/preview.md
```

## 05 · 自动回归

[工作流](../.github/workflows/offline.yml)在 push、pull_request 或手动触发时检查 Ubuntu 和 Windows，Python 3.11 与 3.14 共四组。只读仓库，不持久化检出凭据。无需配置机密。托管环境须能获取 Actions 和 Python，不访问模型或 EDA。先用维护机的 PyYAML 可选检查矩阵，后两条为 CI 实际运行的命令。

```powershell
python -B -X utf8 -c "import yaml; w=yaml.load(open('.github/workflows/offline.yml'), Loader=yaml.BaseLoader); print(w['on'],w['permissions'],w['jobs']['replay']['strategy'])"
python -B -X utf8 -S -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw 'tests' }
python -B -X utf8 -S -m tools.preview
if ($LASTEXITCODE) { throw 'preview' }
```

实测 Windows、Python 3.14.6，76 项通过，快照和 CLI 复测退出 0。未在 GitHub 上触发。首推后按同一提交核对四组日志，重跑失败组合并记录差异。动作固定到提交，更新时先核对上游标签。

```powershell
git ls-remote https://github.com/actions/checkout.git 'refs/tags/v6.0.3*'
git ls-remote https://github.com/actions/setup-python.git 'refs/tags/v6.3.0*'
```

开发提交记录，暂存后执行 P0 的差异检查，复跑不需要重复提交。

```powershell
git add -- .github/workflows/offline.yml docs/preview.md
git commit -m 'ci: check offline tests and P4 evidence on Windows and Linux' -- .github/workflows/offline.yml docs/preview.md
```
