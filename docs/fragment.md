# LoadLab 30 · 最小原理图片段

起点 737f1da。仅在本机半离线模式创建新目录。用嘉立创 EDA 专业版 4.1.128 的[命令行客户端](https://prodocs.lceda.cn/cn/api/guide/cli.html)，仅向系统器件库查询公开 C 编号。预期以下两条信号链可在同一页编辑。J1 为边界测试排针，DUT_POS 只作正端电压取样。无功率通路、无实际 DAC 或运放、无关断电路，不能接入被测电源。

| 位号 | 料号 | 按引脚编号从 1 开始的网络 |
|---|---|---|
| J1 | [C124379](https://www.lcsc.com/product-detail/C124379.html) 1×5 | DAC_BUF、I_SET、AGND、V_DIV、DUT_POS |
| R1 | [C25810](https://www.lcsc.com/product-detail/C25810.html) 18 kΩ | DAC_BUF、SET_MID |
| R2 | [C21190](https://www.lcsc.com/product-detail/C21190.html) 1 kΩ | SET_MID、I_SET |
| R3 | C21190 1 kΩ | I_SET、AGND |
| R4 | [C25805](https://www.lcsc.com/product-detail/C25805.html) 110 kΩ | DUT_POS、V_DIV |
| R5 | [C25804](https://www.lcsc.com/product-detail/C25804.html) 10 kΩ | V_DIV、AGND |

R1 + R2 实现 19 kΩ。无负载时 2 V 设流输入对应 100 mV，24 V 取样对应 2 V。按独立期望复核 6 件、15 脚和 6 网，拒绝交换 I_SET 与 V_DIV、缺件、重号、意外料号、错误值及 DRC 错误。先在离线测试中注入错连。每次仅用全新的 runs 子目录，关闭本轮新建的隐藏会话，重开后取 JLCEDA 网表和原生规则报告。任何失败保留现场，不能据此标记整机通过。
