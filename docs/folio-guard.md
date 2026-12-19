# 多页原理图的人工修改保护

目标是在同一份已验原理图中，保留用户另存的文字、器件、线段、锁及从属属性，只允许明确选中的独立功能组标题和页脚说明改字。只读接口不启动 EDA。页标题、跨页索引、评审提示、网络标签及器件属性不能通过该接口改写。

## 三个版本

- 原始生成目录需要完整的工程、任务、回读、创建回执和原生核对报告。对照全工程摘要和物理器件标识。
- 人工保存目录是同源的已关闭副本。按图页 UUID 与本页图元 ID 对齐，保留用户的修改。跨页分部应保持同一物理身份。列出变动图元、同一器件的其他分部、原方案同网端点所在页和新旧网标。页序、身份、原生库或工程配置无法确认时停止。
- 保存后的结果必须在第三个目录。校验用户保存版和结果之间的全部差异，只允许批准文本的内容字段改变。时间戳和存盘流水号不能充当修改依据。单独执行原生重开、网表、DRC 和审图，不能据此确认电气或制造合格。

4.1.128 在新会话中保存图页，会把该页 `SCH_PAGE` 文档头的 `client` 改为新的 16 位十六进制客户端标识。比对设计时允许这个字段换值，仍检查字段存在性、格式、文档 UUID、编辑器版本与原生库。审批摘要绑定未规范化的工程字节，预览后再次保存仍须重新确认。

## 手工改线

预览检查手工改动的图页。按原生线组、线段与网标还原每页的连接图，使用真实分部的物理脚号和位置，按同名网络关联其他图页。`wire_analysis` 列出受影响页、线组、新旧端点和分支、分割与合并关系、受影响网络及待查项。纯正交交叉不形成结点。分支须在公共端点连接；端点落在另一段的中部、共线重叠或引脚位于线段中部时，要求人工消除歧义。

允许保留端点和网络一致的手工折线、分支及分组变化，仍须做原生整板网表和 DRC 复核。不同原生线组即使几何端点重合，客户端也可能将未命名的线组导出为独立网络。断开必连脚、接入不连接脚、同点异网、跨页网名错配、缺失标识及明确锁定对象被改动时停止。仅支持正交线和位置可核的平移，旋转、镜像等导致端点无法还原时停止。

独立注释的变更不得触及手工或锁定导线及网标。若文字和线段或网标的估算外廓相交，`wire_conflicts` 会列出相关线组。批准后以用户保存版为复制源，再逐项核对写入范围外的对象。预览无法证明接触关系时，保留原件和冲突记录，人工修正后重新预览。禁止借由覆盖、删除或重建导线消除冲突。

## 调用

仓库根目录，Python 3.11+，各目录均是 `runs` 下独立的 `drawing-*`。用 `copperpact.folio_guard.review(base, current)` 盘点变动和可编辑说明。提案为非空列表，每项给出从 1 开始的 `page`、独立文字的原生 `id`、`before` 原文和 `after` 新文。新文限单行，宽度估算不增加，组标题保留编号。原生明确锁定、与手改同对象、旧值不符、审批后任一文件变动均不得执行。部分客户端写出的独立文字缺少锁字段，报告单独标出未知状态，严格模式要求明确的未锁定证据。

```python
from copperpact.folio_guard import review

inventory = review(base, current)
proposal = review(base, current, changes)
# 先核对差异和范围，另行取得写入授权。
checked = review(base, current, changes, approval=approved_digest)
# 执行器只操作人工保存版的全新副本。
saved = review(base, current, changes, approval=approved_digest, result=closed_copy)
```

`status=rejected` 表示有冲突，`review_required` 仍需审核。无效输入、过期摘要和不完整证据会抛出异常。仅在审批摘要匹配且 `can_apply` 为真时才可进入独立的写入流程。失败保留三个版本及原生回执，从新的只读比对重新开始，禁止覆盖原件。

```powershell
python -B -X utf8 -S -m unittest tests.test_folio_guard -q
```

预期退出 0。测试用合成的多页工程，覆盖不相交的改动、同一对象冲突、锁字段、页面变化、跨页依赖和结果意外修改。

## 在新副本执行

命令行入口还需要基线的 `netlist.json`。提案文件的唯一字段为 `changes`，值为上述改字列表。用两个已关闭的同源工程，先盘点、后预览。可在每一步增加 `--strict`，预览与批准须保持一致。

```powershell
$argsGuard = @('folio-edit', $base, $current, '--json')
python -B -X utf8 -S -m copperpact @argsGuard
$plan = python -B -X utf8 -S -m copperpact @argsGuard --changes $file | ConvertFrom-Json
$plan.changes
$plan.protected
$plan.conflicts
```

只有在获得真实写入授权并逐项确认预览后，才运行下一步。使用已连接的嘉立创 EDA 专业版半离线客户端，适配接口参考 4.1.128。

```powershell
python -B -X utf8 -S -m copperpact @argsGuard --changes $file --approve $plan.input_sha256
```

执行器先核对副本、所有待改图页及文本，再比较人工版的原生整板网表与 DRC。人工接线改变电气结果时停止。只写批准的内容字段，保存关闭并重开原生副本，重新核对文本、物理器件标识、全量引脚和 DRC。输出目录含提案、前后网表和最终报告。退出 5 表示盘点、预览或待审，1 表示不一致，2 表示输入或审批无效，4 表示原生操作失败。操作中断时仅保留已有记录，禁止据此认定修改成功。

```powershell
python -B -X utf8 -S -m unittest tests.test_folio_guard tests.test_folio_edit tests.test_folio_wires -q
```

预期退出 0。离线替身应在批准失效或端点变化时阻止执行，并检出重开后的新规则告警。
