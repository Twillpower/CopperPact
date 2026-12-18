# LoadLab 30 原理图排版验收

输入为 c732b26 的 examples/p2/bench.json 和 P3、P4 逐脚预期。只在 runs 新建图页，保留原图和人工存档。排版不调整器件、网络、设计值或放行条件。独立保护仍缺失，禁止上电。

参考 [开源电子负载图 1](https://oshwhub.com/666asdfas/project_kcmqhdzf) 的功能分区、局部连线和标题栏留位，以及 [立创开发板数字电压电流表](https://wiki.lckfb.com/zh-hans/dwx-cw32f030c8t6/training/voltammeter-bootcamp/voltammeter.html) 的分区和电源方向。下面的数值是本项目的版面预算。

- 每个功能组使用原生非电气矩形、中文标题和局部说明。保留 A4 标题栏，不以导线画框。
- 按接口、设流、反馈和功率路径阅读。分压节点向下接低端电阻。电源朝上、地朝下。以网络名跨区，同区相邻器件短接，分支可见。每段水平或垂直导线不超过 100 个画布单位。
- 关闭重开检查模块、导线和独立逐脚表，原生 DRC 必须为空。检查 PNG 的字线遮挡、框内留白、引脚方向、文字和标题栏。旋转后引脚方向、网络、版面或图页回读异常时保留失败目录，检查后用新目录重跑。

从 CopperPact 仓库根目录执行，环境沿用 P4 的本地嘉立创 EDA 专业版 4.1.128 半离线模式。以下为计划。

```powershell
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage divider
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage feedback
python -B -X utf8 -S -m copperpact schematic examples/p2/bench.json --stage power
python -B -X utf8 -S -m unittest discover -s tests
```

生成成功仍应返回 5 并要求复核，回读失败应返回 4，离线测试预期为 0。恢复时打开原有完整工程目录下的 LoadLab.eprj3。
