# LoadLab 30 · 最小原理图片段

> 历史版本记录。复跑下文请使用 [b41940b 源码](https://github.com/Twillpower/CopperPact/tree/b41940b)或文中指定的提交。当前用法见[首次体验](try.md)。

起点 55f0449。仅在本机半离线模式创建新目录。用嘉立创 EDA 专业版 4.1.128 的[命令行客户端](https://prodocs.lceda.cn/cn/api/guide/cli.html)，仅向系统器件库查询公开 C 编号。预期以下两条信号链可在同一页编辑。J1 为边界测试排针，DUT_POS 只作正端电压取样。无功率通路、无实际 DAC 或运放、无关断电路，不能接入被测电源。

| 位号 | 料号 | 按引脚编号从 1 开始的网络 |
|---|---|---|
| J1 | [C124379](https://www.lcsc.com/product-detail/C124379.html) 1×5 | DAC_BUF、I_SET、AGND、V_DIV、DUT_POS |
| R1 | [C25810](https://www.lcsc.com/product-detail/C25810.html) 18 kΩ | DAC_BUF、SET_MID |
| R2 | [C21190](https://www.lcsc.com/product-detail/C21190.html) 1 kΩ | SET_MID、I_SET |
| R3 | C21190 1 kΩ | I_SET、AGND |
| R4 | [C25805](https://www.lcsc.com/product-detail/C25805.html) 110 kΩ | DUT_POS、V_DIV |
| R5 | [C25804](https://www.lcsc.com/product-detail/C25804.html) 10 kΩ | V_DIV、AGND |

R1 + R2 实现 19 kΩ。无负载时 2 V 设流输入对应 100 mV，24 V 取样对应 2 V。按独立期望复核 6 件、15 脚和 6 网，拒绝交换 I_SET 与 V_DIV、缺件、重号、意外料号、错误值及 DRC 错误。先在离线测试中注入错连。每次仅用全新的 runs 子目录，关闭本轮新建的隐藏会话，重开后取 JLCEDA 网表和原生规则报告。任何失败保留现场，不能据此标记整机通过。

## 正式仓库根目录复现

使用 PowerShell 7、Python 3.11+。先检查离线反例。后两项需要已运行的半离线嘉立创 EDA 专业版，lceda-pro.exe 在 PATH 内并可访问系统器件库。程序不切换全局模式。仅发出固定料号的库查询，原话不传给 EDA。

```powershell
python -B -X utf8 -S -m unittest tests.test_schematic -v
python -B -X utf8 -S -m copperpact schematic examples/p1/conflict.json
if ($LASTEXITCODE -ne 1) { throw 'power guard' }
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json
if ($LASTEXITCODE -ne 5) { throw 'inspect project' }
python -B -X utf8 -S -m tests.eda_swap
if ($LASTEXITCODE -ne 0) { throw 'inspect swapped signals' }
```

入口会重新执行设计审查。1 拒绝，2 输入无效，3 待澄清，4 操作或回读失败。5 表示片段核对完成，仍需人工审查。降额只记录为建议，不改变分压比。按标准错误流打印的目录定位结果。保留完整 LoadLab 目录，在客户端打开其中的 LoadLab.eprj3。preview.png 来自原生图页导出，verification.json 含输入和图页摘要、提案、回读及限制。仅在重开验证后生成报告。客户端自行附带空 PCB 和面板，未做 PCB 设计。封装只核有记录，后续需核对物理焊盘。

## 现场与恢复

最初空索引刚打开就检查状态，收到 REQUEST_TIMEOUT，已关闭该隐藏会话。复核发现客户端自行创建了 Board1 和 P1。现等待默认图页落盘，再轮询工程就绪，按实际图页名称执行。不得同时用别的编辑器改写现场。若系统库、加载或校验失败，查本次目录中最后一份 invoke 响应和关闭记录，核对 CLI 版本、默认图页、料号及目录权限后重新执行。每次使用新目录，禁止直接向失败工程重复写入。命令不接收外部工程路径。原始响应不入库。

本机 4.1.128.eafc08c8 与 Python 3.14.6，正例重开得到 6 件、15 脚、6 网，原生规则数组为空，预览可读。另一次包装命令把待审退出码传给了父进程，复核 Python 原始退出码为预期的 5。T15 超功率反例退出 1。

独立反例 tests.eda_swap 在全新空工程仅交换 J1.2 和 J1.4 的 I_SET 与 V_DIV。原生 DRC 仍为 0，回读准确定位 J1 的两处差异，内存中对调还原后其余检查全过，测试退出 0。故障工程只作本机反例。正式 T06 仍需在完整工程交换 ADC 映射并验证 PCB 物理连通。
