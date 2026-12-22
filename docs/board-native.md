# 从已核验原理图生成 PCB 副本

适用于嘉立创 EDA 专业版 4.1.128 半离线、单页单板、空 PCB、顶面零度器件与双面布线。配合[离线布局布线](board-plan.md)和[交付规范](hardware-delivery.md)的 H03～H09 使用。用户确认必须覆盖当前源工程、布局、布线、打孔及导出范围。原生适配器只接收上层已授权的任务。预览、单元测试和普通离线导出不会启动客户端。

## 操作边界和验收条件

1. 在复制之前核实源工程指纹、图页重开记录、独立逐脚结果和 PCB 空白状态。只操作新建副本的专属 CLI 会话。器件位号、物理身份、料号、项目内封装和引脚网络必须与原理图逐一对应。已布线、已有板框、错页和错误工程均应停止。
2. 在原生编辑器[导入原理图变更](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_document.importchanges.html)，检查实际器件和焊盘。原点为矩形板框左下角，向右、向上为正。顶面和底面分别为 1 和 2。按 1 mil 等于 25.4 µm 映射，画闭合板框，移动器件及位号，写入[过孔](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_primitivevia.create.html)和[走线](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_primitiveline.create.html)。禁止调整网表或放宽规则。
3. 保存、关闭并重开。将原生网表、物理焊盘及图元读回与预览独立比较。铜线只允许同层、同网、等宽的共线等价分段。重建覆盖区间后检查缺口、额外段及重叠段。原理图文件和原件摘要必须不变。要求[原生规则检查](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_drc.checkdetailed.html)完整，飞线、错误及失败项均为零。只有通过这些检查后才在重开的副本[导出原生 Gerber](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_manufacturedata.getgerberfile.html)。
4. 检查原生 ZIP 文件完整性和应含层，保留压缩包和回读记录。原生输出可能含器件自身的阻焊、助焊、丝印和工程属性。离线 CAM 只按提供的简化几何和规则复算。须另行复核工艺、丝印、钢网、贴片角度、逐层 CAM、载流、热设计和实物。任何结果都不授权生产。

## 离线复查

在正式仓库根目录使用 Python 3.11 或更高版本。预期退出码为 0。对照改名换参和故意破坏的读回，覆盖错位、错网、错封装、断线、异层、孔径和缺规则等情形。真实客户端写入及重开另记结果。

```powershell
python -B -X utf8 -S -m unittest tests.test_board_native -v
```

若中断或回读不一致，保留新副本及已有记录，检查错误对应的步骤。禁止重放不确定的写入。只有核清失败原因并重新预览、授权后才从未变的原件新建另一份副本。

### 空网络的删除记录

导入空 PCB 时，编辑器可能留下空网及其规则选择器的删除标志。只接受这两个对象的精确空身份和空载荷，且须成对出现、无重复。保留有名网络和规则检查，未识别的删除仍须停止。已经写入的副本禁止重新导入。重新核对原件与已存几何后，只允许走独立的重开读回和导出路径。
