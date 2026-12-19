# LoadLab 30 原理图排版验收

> 历史版本记录。复跑下文请使用 [b41940b 源码](https://github.com/Twillpower/CopperPact/tree/b41940b)或文中指定的提交。当前用法见[首次体验](try.md)。

输入为 c732b26 的 examples/p2/bench.json 和 P3、P4 逐脚预期。只在 runs 新建图页，保留原图和人工存档。排版不调整器件、网络、设计值或放行条件。独立保护仍缺失，禁止上电。

参考 [开源电子负载图 1](https://oshwhub.com/666asdfas/project_kcmqhdzf) 的功能分区、局部连线和标题栏留位，以及 [立创开发板数字电压电流表](https://wiki.lckfb.com/zh-hans/dwx-cw32f030c8t6/training/voltammeter-bootcamp/voltammeter.html) 的分区和电源方向。下面的数值是本项目的版面预算。

- 每个功能组使用原生非电气矩形、中文标题和局部说明。保留 A4 标题栏，不以导线画框。
- 按接口、设流、反馈和功率路径阅读。分压节点向下接低端电阻。电源朝上、地朝下。以网络名跨区，同区相邻器件短接，分支可见。每段水平或垂直导线不超过 100 个画布单位。
- 关闭重开检查模块、导线和独立逐脚表，原生 DRC 必须为空。检查 PNG 的字线遮挡、框内留白、引脚方向、文字和标题栏。旋转后引脚方向、网络、版面或图页回读异常时保留失败目录，检查后用新目录重跑。

从 CopperPact 仓库根目录执行，环境沿用 P4 的本地嘉立创 EDA 专业版 4.1.128.eafc08c8 半离线模式。排版前的 P4 电路基线为 c732b26，排版验收计划为 cd45309。

```powershell
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage divider
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage feedback
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage power
python -B -X utf8 -S -m tests.eda_feedback_swap
python -B -X utf8 -S -m unittest discover -s tests
python -B -X utf8 -S -m tools.preview
Get-FileHash docs/assets/power-layout.png
```

生成成功仍应返回 5 并要求复核，回读失败应返回 4，离线测试预期为 0。恢复时打开原有完整工程目录下的 LoadLab.eprj3。

## 实测

| 图页 | 功能框 | 器件 / 引脚 / 网络 | 最长直线段 | 总线长 | DRC | 退出码 |
|---|---:|---:|---:|---:|---:|---:|
| 双分压 | 3 | 6 / 15 / 6 | 75 | 845 | 0 | 5 |
| 恒流反馈 | 5 | 13 / 36 / 12 | 100 | 2105 | 0 | 5 |
| 恒流与功率输入 | 6 | 21 / 55 / 16 | 100 | 3195 | 0 | 5 |

对照[原图](assets/power.png)与[新版](assets/power-layout.png)。原图把 R4 与 R5 拉开了 320 个画布单位，整页共 4420。新版将低端电阻和分流电阻竖放，运放补偿与继电器续流就近回接。按图页中隶属 WIRE 的 LINE 统计，每段长度为两端坐标差绝对值之和，不计图框和器件内部图形。新版与重开报告的 layout 字段一致。总线长下降约 28%，仅描述原理图。对两版重开报告按位号比较料号、型号、封装、数值和逐脚网络，反馈图和功率图均未变化。

第一次分压试验把同一个 T 点拆成两个导线组，画面有圆点，回读 R2.2 却得到 `$1N12`，另有两条 SHOWDANDLING，退出 4。改成同组内分段并共享端点后通过。首轮功率图 D1 型号和电源网名相挤，调整间距并将线圈供电移至 D2 旁。重新导出检查了功率图的标签、分支与标题栏。自动检查覆盖框数量、位置、标题锚点、正交线段和跨框问题，仍需目检字形及器件外廓。

反例单独建图交换 U1.5 和 U1.6，DRC 为 0，逐脚预期识别错接，测试退出 0。离线回归 79 项及原快照重放均退出 0。原始离线快照与连接表保持不变。新版 PNG 的 SHA-256 为 `32a2d5fa1e092970833a16414ed73dbc10d91d190e8507069dcc5ca2b3787e7d`，对应图页为 `d29e0fa13d69109cb1dc7c62b1d0a28571e95b0eaf1c9b3dda241dea4adf4ca1`。新建工程的标识与日期可能变化。
