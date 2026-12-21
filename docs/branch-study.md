# 三路供电的共同引线与模型复核

目标是按工况查询系统库、复核不同厂商的手册与实际器件，再用原生分支连接同组取电端。供电变化时，必须从实际线段重建接点，检查每个端点都需要同一改接。遇到手调先协商，确认只改网名后仍须重新预览。原生对象身份、引脚、锁定、接线或线形有冲突时停止，保留所有源工程。

原生 PSpice 与 ngspice 分开记录。核对输入端点、网表、模型版本、测量时窗和单位。未取得原生测量、波形不完整或工况不对应时均不得给出等效结论。

新对话中输入「查阅 ST 系列名 手册」可以独立查阅有产品摘要、绝对额定值、静态参数及订货表的 STPS 系列。核对额定值、测试条件、订货后缀和页码。只生成研究记录，不能据此执行模型或替换原理图中的器件。

## 设计和改接

从仓库根目录按[助手启动与配对](assistant.md#启动与配对)启动 0.12.0。使用三路同步负载阶跃，注明整流器「低漏电」或「低正向压降」优先。需要共线时注明「B 路输入、使能和输入旁路采用共用供电分支」。同一功能区内对实际测得的端点布线，其他供电标记仍保留。

程序检索系统库，在 [STPS1L30M](https://www.st.com/resource/en/datasheet/stps1l30m.pdf) 和 [STPS1L40M](https://www.st.com/resource/en/datasheet/stps1l40m.pdf) 两份已核实版本内复核 STmite 料号。比较第 2 页表 5 在 25 ℃ 下 1 A 正向脉冲压降和 20 V 反向漏电的最大值。第 1 页核对封装、极性和额定值。耐压按至少两倍标称输出初筛，平均电流额定值与升压开关限流上限比较。不能据此推断浪涌、热、反向恢复或实际效率。电路仿真用通用肖特基参数，未按 ST 器件拟合。选型记录中 `study.selected.diode` 含两个参数和文档摘要。仅查阅其他 STPS 手册不会扩大允许出图的范围。

切换供电时，先在已核验工程的「打开手工副本」中用 Shift+D 按参考点移动线段。保持叶端与网标连接，保存后输入「核对手改」，确认重开。再单独调整输入范围。若供电切换影响手调线，先检查列出的每个叶端。可取消改版，也可保留走线、仅改网名。后者仍需核对新的线组、工况与预览，再确认执行。重开应保持全部线段和其他原生对象。多线组接点、环路、悬空分叉、其他负载和锁定对象均停止。失败时保留现场，按[手工恢复步骤](assistant.md#保留电源图手工调整)重新核对。

## 本地 PSpice 对照

从仓库根目录使用 Python 3.11 以上版本、PyMuPDF、[三路阶跃环境](vendor-step.md#开始)及本人有权使用的厂商文件。将命令中的路径替换为本机已保存重开的三路阶跃目录和导出目录。默认向 TI 获取模型及手册，可用 `--ti-assets` 指定本地目录。助手离线查阅 ST 时，另将所需手册按小写系列名或完整型号加 `.pdf` 存入同一目录。

```powershell
python -B -X utf8 -S -m unittest tests.test_cross_supply tests.test_load_step tests.test_supply_study -q
python -B -X utf8 -S -m copperpact.pspice runs/drawing-example
python -B -X utf8 -S -m copperpact.pspice runs/drawing-example --compare runs/pspice-example
python -B -X utf8 -S -m copperpact.pspice runs/drawing-example --st-model --ngspice ngspice_con.exe
python -B -X utf8 -S -m copperpact.pspice runs/drawing-example --st-model --ngspice ngspice_con.exe --compare runs/pspice-st
```

1. 测试命令成功返回 0。导出成功返回 0 并给出新的本机目录，无需启动 EDA、Codex 或 PSpice。禁止将含厂商库的目录当作可分发软件包。使用源工程记录、手册和哈希重建电路，禁止执行存档里的网表文本。
2. 降压使用未改写的 SLVMBW3A。升压仍折叠重复的 PARAMS。为适配 PSpice 的顶层子电路定义规则，只对升压和线性稳压运行副本中的重名标识增加前缀。核对 `manifest.json` 中各库原始与运行摘要、标识变动、工况和网表指纹。输入升沿、共源电阻、负载、外部元件和连接与核验版相同。求解器、数值选项和采样方式不同。
3. 在具备文本电路运行权限的 Cadence PSpice 环境中，以该目录为工作目录分别运行各 `.cir`，保留标题和三路电压打印表，将文本输出按同名 `.out` 放在同一目录。可参考 [TI 申请入口](https://www.ti.com/tool/PSPICE-FOR-TI)与 [PSpice 参考手册](https://rincon-mora.gatech.edu/spice/pspice.pdf)。请自行核实具体版本的文件导入和模型限制。
4. 运行第三条命令比较输出。只读对应标题的 TIME、V(OUT)、V(ANA)、V(VC) 四列，要求从 0 到 2.16 ms 每 100 ns 一点。按起始、增载、满载、卸载、恢复输出三路电压与均值差，另报满载纹波差。原生表按均匀采样点积分，可能遗漏采样间尖峰。退出 0 表示指定电压时窗筛查通过，2 表示越界，1 表示文件、依赖、版本或测量不符。检查标题、完整打印表及运行日志，必要时从未变更的核验版重新导出。该检查不覆盖电流、器差和所有瞬态，不验证文本来源的真实性，也不判定仿真器等效。

### ST 整流器的独立复算

第四、五条为可选对照。将可执行文件名换成本机 ngspice 47 程序路径。使用本地资料时，将 [ST 产品页](https://www.st.com.cn/zh/diodes-and-rectifiers/stps1l40m.html)的 Power Schottky diode PSpice models 10.0 存为 `st_power_schottky_diodes_pspice_models_v6.zip`，与 TI 模型放在同一 `--ti-assets` 目录。自动下载会核对同一版本。申请使用或下载前请检查厂商条款。

- `--st-model` 校验订货号、物料、极性、压缩包、库和单个模型摘要，仅替换本次复算的整流器。保留设计时的原始近似模型结果。新的工况标识与原对照不可混用。
- `--ngspice` 在独立临时目录使用同一展开电路与 ngspice 求解选项，降压使用经核对的适配版。导出时额外生成 `ngspice.json`，含测量值、输入、降压库及网表摘要。该步骤不运行 PSpice，也不替代原工程验收。没有此选项时，比较参照仍是初始设计仿真，须同时考虑整流器和求解器的差异。
- 在第四条产生的目录中完成原生复算后，将第五条的目录换成该目录。命令会重新计算 ngspice 参照，避免采信外部修改的测量文件。原生输出缺失、工况不符或模型版本发生变化时停止，不能混合不同目录的文件。

## 升压输出电容筛查

从仓库根目录使用上述三路阶跃依赖，替换已核验工程、厂商包和可执行文件路径。需要已核验的 ST 订货号才能带 `--st-model`。原设计使用通用整流器时省略该选项。建议先核对本地版本是否提供授权批处理接口。[TI 免费版](https://www.ti.com.cn/tool/cn/PSPICE-FOR-TI) 需要申请，尚未证实该版本可运行外部文本电路或批处理。这里只支持本人有权使用的运行方式。

```powershell
python -B -X utf8 -S -m unittest tests.test_ripple tests.test_load_step tests.test_cross_supply tests.test_joint -q
python -B -X utf8 -S -m copperpact.ripple runs/drawing-example --st-model --ti-assets assets --ngspice ngspice_con.exe
python -B -X utf8 -S -m copperpact.ripple runs/drawing-example --st-model --ti-assets assets --ngspice ngspice_con.exe --pspice-cmd "$env:PSPICE_CMD"
python -B -X utf8 -S -m copperpact.ripple runs/drawing-example --st-model --ti-assets assets --ngspice ngspice_con.exe --compare runs/ripple-example
```

1. 第一条为隔离回归。第二条启动 ngspice 47，按电容档分别使用相同的三路阶跃、负载、温度及模型。保持原有供电路径、反馈、串联电阻与其余外围值。只改升压输出电容，记录每档的工况标识。每次运行在 `runs` 下新建 `ripple-` 目录，子目录名是电容量，单位 nF。
2. 第三、四条是可选的两种原生对照方式。第三条要求环境变量 `PSPICE_CMD` 指向可信且获许可的工具绝对路径，按 [Cadence 社区的批处理说明](https://community.cadence.com/cadence_technology_forums/pcb-design/f/pspice/59392/monte-carlo-simulation-automatically-modifies-component-tolerances/1398289)逐工况调用 `psp_cmd.exe -r`。仅运行本次新建的网表。在支持导入文本电路的环境中也可分别运行第二条导出的每份电路，将同名 `.out` 放回各自的档位目录，再用第四条读取整轮目录。不能混用两种方式。任一工况缺失、输入文件变化、标识或采样不符时停止。文本核对不能证明其来源，需另核查求解器和日志。
3. 搜索范围是原值及更高的已支持标称值，按 2.2、4.7、10 µF 排列。先复核 ngspice 的启动、压差、三路电压、纹波、电流与恢复。进行原生对照时也要求三路采样电压和指定纹波均通过。取所有输入端点和参与比较的求解器中最差的 A 路满载峰峰值，选择满足 15% 设计余量的最小合格档。无法达到时保留失败，不扩大搜索范围。
4. 退出 0 时 `plan.json` 给出建议。2 表示无合格档，1 表示输入、运行或核对失败。查看每档的 `ngspice.json` 和原生对照时的 `comparison.json`。修复缺项后从核验工程重新运行。未写入原理图，不覆盖原始计算。单一 ESR 的标称仿真不覆盖直流偏压、温漂、容差、布线及不同负载条件。仍需核查实际器件和测量。
