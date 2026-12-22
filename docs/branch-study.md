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

从仓库根目录使用上述三路阶跃依赖，替换已核验工程、厂商包和可执行文件路径。需要已核验的 ST 订货号才能带 `--st-model`。原设计使用通用整流器时省略该选项。[TI 免费版](https://www.ti.com.cn/tool/cn/PSPICE-FOR-TI) 需要申请并完成本机安装与激活。请先核对当前许可和运行程序来源。

PSpice for TI 23.1 带有 `pspice.exe`。第三条命令可将 `PSPICE_CMD` 设为它的绝对路径，程序按 `-r -e` 运行每个工况并退出。单用 `-e` 会打开电路等待操作。命名节点使用 `V([节点名])`，否则可能触发 ORPSIM-16306。线性稳压器的悬空 NC 脚在本机模型内部只有一个连接。用仿真专用的 0 A 理想电流源表示开路，解决 ORPSIM-15141，保留模型原文，不向原理图添加元件。旧导出目录需重新生成。

求解失败时进程也可能返回 0。检查原生输出的工况、错误、完成标记及 21,601 个时间点。电压节点、采样次序或端点不一致时停止。允许打印表在标称时刻的 100 ps 范围内舍入，间隔仍为 100 ns。以同样的观察窗复算三个电源输出，保留两种求解结果及各自与设计限值的差距。

```powershell
python -B -X utf8 -S -m unittest tests.test_ripple tests.test_load_step tests.test_cross_supply tests.test_joint -q
python -B -X utf8 -S -m copperpact.ripple runs/drawing-example --st-model --ti-assets assets --ngspice ngspice_con.exe
python -B -X utf8 -S -m copperpact.ripple runs/drawing-example --st-model --ti-assets assets --ngspice ngspice_con.exe --pspice-cmd "$env:PSPICE_CMD"
python -B -X utf8 -S -m copperpact.ripple runs/drawing-example --st-model --ti-assets assets --ngspice ngspice_con.exe --compare runs/ripple-example
```

1. 第一条为隔离回归。第二条启动 ngspice 47，按电容档分别使用相同的三路阶跃、负载、温度及模型。保持原有供电路径、反馈、串联电阻与其余外围值。只改升压输出电容，记录每档的工况标识。每次运行在 `runs` 下新建 `ripple-` 目录，子目录名是电容量，单位 nF。
2. 第三、四条是可选的两种原生对照方式。第三条要求环境变量 `PSPICE_CMD` 指向可信且获许可的工具绝对路径。TI 23.1 按上文调用 `pspice.exe`。提供独立批处理程序的版本还可按 [Cadence 社区的批处理说明](https://community.cadence.com/cadence_technology_forums/pcb-design/f/pspice/59392/monte-carlo-simulation-automatically-modifies-component-tolerances/1398289)逐工况调用 `psp_cmd.exe -r`。仅运行本次新建的网表。在支持导入文本电路的环境中也可分别运行第二条导出的每份电路，将同名 `.out` 放回各自的档位目录，再用第四条读取整轮目录。不能混用两种方式。任一工况缺失、输入文件变化、标识或采样不符时停止。文本核对不能证明其来源，需另核查求解器和日志。
3. 单颗搜索范围是原值及更高的已支持标称值，按 2.2、4.7、10 µF 排列。先复核 ngspice 的启动、压差、三路电压、纹波、电流与恢复。进行原生对照时也要求三路采样电压和指定纹波均通过。取所有输入端点和参与比较的求解器中最差的 A 路满载峰峰值，初选满足 15% 设计余量的最小合格档。
4. 若初选档令其中一个求解器的最差纹波增大，追加一次两颗同规格电容并联的计算。每支路串接独立的原值 ESR。各端点均重新求解。只有通过所有筛查、两套求解器的最差纹波分别小于原值，且联合最差值低于初选档时才建议并联。子目录为每颗电容的 nF 数加 `x2`。使用 `--compare` 时若缺少该目录，按提示在新导出的子目录中完成各端点原生仿真，将整个子目录放入此次对照目录并重跑。不得借用其他档位的输出。
5. 退出 0 时 `plan.json` 给出建议，`proposed_nf` 为总标称值。建议并联时，`unit_nf` 和 `proposed_count` 分别给出单颗标称值和数量。2 表示无合格方案，1 表示输入、运行或核对失败。查看每档的 `ngspice.json` 和原生对照时的 `comparison.json`。修复缺项后从核验工程重新运行。未写入原理图，不覆盖原始计算。标称仿真不覆盖直流偏压、温漂、容差、布局和其他负载条件。并联方案还需核查占板空间和启动浪涌。

## 按仿真建议在副本上并联输出电容

从仓库根目录启动。需要具备前台接口的嘉立创 EDA 专业版、铜契 0.12.0、本机已登录的 Codex CLI、ngspice 47、合法安装的 PSpice for TI 和三路阶跃模型包。将路径改为本机核验版、模型包和可执行程序的实际位置，`PSPICE_CMD` 为已核实的绝对路径。第一条是隔离测试，第二条仅在得到模型与副本写入授权后使用。

```powershell
python -B -X utf8 -S -m unittest tests.test_filter_edit tests.test_ripple tests.test_cross_supply -q
python -B -X utf8 -S -m copperpact.agent_server --eda --resume runs/drawing-example --codex-calls 1 --ti-assets assets --ngspice ngspice_con.exe --pspice-cmd "$env:PSPICE_CMD"
```

1. 在插件配对后选择 Codex，发送「根据双求解器仿真优化升压输出纹波并预览改图」。也可先发送「用 PSpice 优化升压输出纹波」查看数据，再发送改图请求。若本对话没有对应的原生筛查，先执行完整的双求解器筛查。程序会复核设计身份、模型、展开网表、原生输出和 ngspice 各工况记录。只使用自己生成并保管的本机记录。摘要不能认证第三方测量来源。
2. 仅将本次需求及候选数值发送给模型，消耗一次请求。模型只能建议候选行并解释取舍。仅支持上文两套结果分歧后通过全部复核的并联方案。实际查库限定为三星 CL21A 系列、0805、±10%、X5R 和至少 10 V 的已支持档位。旧符号、引脚、封装或显示值不符，目标受保护或原功能区无法安全放置时停止。
3. 检查预览中的旧位号、新位号、两条引线、容量及料号。库查询和原生图页可能对符号本体采用相反的局部 Y 方向。新增并联支路时同时避让两种边界，按实际旋转、镜像和位置变换，保留原有引脚及标注。若找不到空位则停止。确认只修改副本后，在控制条继续或单步操作。换料、放置、两条连接完成后选择保存核验。自动关闭并重开，对照独立引脚预期、封装、原生 DRC 及原有图元。还需在导出图中目检引线和符号边框。源图或预览身份变化时确认失效。
4. 重开核验通过后，按两颗回读容量、两端网络和受保护的其余电路重建网表。两个求解器均重新运行，三路负载、模型版本和判据与改图前相同。查看副本的 `filter.json` 和对应 `runs/post-filter-*` 目录中的 `result.json`、`ngspice.json`、`comparison.json` 和原生输出。两种最差纹波均需下降，联合最差还要优于单颗初选且满足余量。原模型未覆盖 PCB 寄生，ESR 沿用单颗假设。
5. 发生异常时保留失败现场，不能凭重开报告推定复算成功。重新从原核验版预览并确认。完成的副本可以用相同的 `--resume` 入口恢复复核，后续结构改动仍需从原核验版发起。服务运行期间通过对话查看状态，Ctrl+C 停止。离线测试退出 0 表示通过。

复算成功后可停止服务，将上述第二条命令的 `--resume` 参数换为已核验的副本目录，`--codex-calls` 改为 `0`。恢复时读取同级复算目录，复核两颗电容、原生网表、输出波形及对照摘要。预期显示已核验结果，无需再次求解或确认写入。目录名越界、输入网表变化或证据不匹配时停止。若旧版在恢复时报 `NameError: name 're' is not defined`，保留副本及同级复算记录，更新本地引擎后按上述步骤恢复。
