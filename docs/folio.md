# 多页原理图

新图按[功能框实占范围](folio-packing.md)安排组间距和换行。修改分页后重新提交跨页清单，生成新预览核对。

保存后重开时，磁盘上已有图页文件，不能仅凭文件存在就开始读图。就绪探测使用与多页读取相同的调用时限，复核项目标识和路径对应的状态，等待项目树加载并确认能读到板内图页。失败时保留现场、关闭本轮会话，不自动重放写入。可在项目根目录运行 `python -B -X utf8 -S -m unittest tests.test_library` 核对调用和关闭行为，预期退出 0。

重开后通过 [原生 PNG 导出接口](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.getpngfile.html)取得整套预览。对有 8 MiB 单次返回上限的 CLI，按实际文件字节数、Base64 膨胀和当前页元数据预留空间。多页 ZIP 超限时保持原分辨率，在同一会话只读重导出并按字节偏移取段。上限 32 段、129 MB，核对图页身份、元数据、长度和连续性，再逐页核对名称、大小及 ZIP 的 CRC。此方式要求编辑器重复导出时图像内容稳定。单幅 PNG 超限时按比例降低宽度，从 2400 像素开始，最多三次、最低 1200 像素。超出边界或读回异常即停止并保留现场，不重放写入。可在仓库根执行 `python -B -m unittest tests.test_folio_export` 和 `node regression/folio_export.mjs`，预期退出 0。

对于并联的两端器件，先按每个分支的位号、库名称和文字锚点预留横向空间，再对齐公共竖线。位号和值的估算范围与竖线间保留两个布线栅格。空间不足时重新分栏或停止，实际字形仍须看原生导出。可在仓库根目录运行 `python -B -m unittest tests.test_folio_layout`，不同宽度与单侧、双侧汇接均应保持原网络，预期退出 0。

多页工程以物理器件和脚号为核对单位。每个元件只有一个位号、一份器件和封装绑定。多部件按实际符号分部列出脚号分区。一个器件不得通过复制完整符号并给副本更换位号来冒充分部。需要分部的器件如果没有可核的原生单元映射，必须停止相应的原生写入。

多组图页按完整的网络和目标页号分行列出跨页索引，每增加一行都下移功能区上界。若单项过宽或图面不足，预览会要求重新分组或拆页，不省略网络。对所有引脚朝下的符号，若库外廓仅包住引脚，还要在引脚内端上方预留本体和标签间距。原生导出后仍须检查实际文字与图形。

## 使用流程

在仓库根目录使用 Python 3.11+ 和 PowerShell。先离线运行单元测试。真实生成需已连接的嘉立创 EDA 专业版半离线 CLI。原生接口以 4.1.128 为验证环境。输入文件由调用方提供，文件名可替换，库报告可重复指定。没有已核对的独立清单时先补充资料。

```powershell
python -B -X utf8 -S -m unittest tests.test_folio tests.test_folio_layout -q
$inputs = @('folio', 'design.json', '--expected', 'expected.json', '--symbols', 'symbols.json', '--json')
$preview = python -B -X utf8 -S -m copperpact @inputs | ConvertFrom-Json
if ($LASTEXITCODE -ne 5) { throw '检查输入和查库报告' }
$preview.changes | ConvertTo-Json -Depth 20
$preview.links
$preview.preview_only_pages
```

逐页检查功能分组、引线、网络名、空接、注释和原生分部。确认写入范围并获授权后才单独运行以下命令。预览和重放均不会打开客户端。

```powershell
$result = python -B -X utf8 -S -m copperpact @inputs --approve $preview.input_sha256 | ConvertFrom-Json
$result.checks | ConvertTo-Json -Depth 12
$result.folder
```

仅在拿到完整回读后离线复核，原始输入、独立清单和查库报告保持不变。

```powershell
python -B -X utf8 -S -m copperpact @inputs --observed (Join-Path $result.folder 'observed.json')
```

## 数据约定

| 文件 | 约束 |
|---|---|
| 设计 | `schema` 为 `copperpact.folio.v1`，包含 `project_id`、`name`、`pages`、`parts`、`links`。 |
| 页面 | `pages` 按页序排列。每页有唯一的 `name`、非空的 `groups` 和可选的 `notes` 字符串列表。每组有 `title` 和有序的 `units` 单元名列表。每个单元只放置一次。 |
| 物理器件 | `parts` 按位号索引。每件给出 `code` 和完整的 `pins` 映射。脚号保留为字符串。每脚取网络名或显式 `null`，后者将标为不连接。每个网络至少有两个物理端点。 |
| 分部 | 若另有 `units` 映射，每个后缀对应一组互斥脚号，共同覆盖全部焊盘。页面用 `位号.后缀` 引用。按脚号集合查找唯一原生分部，允许后缀与原生名称不同。未分部直接用位号。 |
| 预期 | `schema` 为 `copperpact.folio.expected.v1`，包括相同的 `project_id`、依据 `source`、只含料号和端点的 `parts`、网络名到页码列表的 `links`。独立编制，页号从 1 开始。设计中的 `links` 仅列所有跨页网名。 |
| 库报告 | `copperpact.library.v1`，含完整摘要、器件和符号标识、焊盘、脚名与几何。多部件需含 `unitGeometries`。不支持同一焊盘重复分配、共用脚分部或缺失原生映射。 |

跨页连接使用同一原理图内的同名网络。页内索引只用于阅读。程序从每个物理引脚所在页面重算跨页清单，并与独立预期和重开后的整板网表比对。不同页面复用相同局部网名会发生合并，应在设计时给局部网分配唯一名称。

## 几何与恢复

按真实本体、引脚、位号、值和引线的范围排布。优先在同一行直连面对面的同网端点。对齐的并联支路按端点连通性组成原生导线组，保留每个分支节点。曾遇到单独创建的相邻线段在导出时变成匿名网，故必须核对整板端点，不能只比较线段。连接引脚偏离 5 单位栅格时拒绝生成，不改变库坐标。

支持 1 至 64 页，每页最多 40 组、120 个单元，仍受图面和 CLI 单次参数容量限制。原生写入使用 A4。大型单一符号可预览 A3。实测仅替换图框符号后仍有原生越界警告，故 `preview_only_pages` 非空时拒绝启动写入。优先选用有真实分部的库符号或在设计和预期中同时调整网名。不可截断引脚。

退出码 0 表示测试通过，5 表示预览或待评审，1 表示回读有差异或 DRC 非空，2 表示输入无效，4 表示客户端或文件操作失败。仅当 `mode` 为 `eda` 且 `consistent` 为真时，才有本轮真实重开的全套一致性证据。可在返回目录下查看 `Circuit`、各页预览、`observed.json` 和 `report.json`。失败后保留已有回执和图页，核对失败阶段和原始输入，重新预览并在新的空工程执行。

保存重开时按页核对图元、分部和空接标记。跨页共用的物理标识必须一致，整板只应导出一个物理器件。离线重放只能检查已提供的记录。仍需独立核查动态显示的元件值、未用脚处理、供电、时序与电气性能。始终保持 `release_allowed=false`。旧单页改版入口依旧仅接收受支持的单页记录。
