# 电气约束复核

按调用方提供的器件证据和有单位的独立约束对多页设计做静态检查。支持反馈稳压、复位门限、电源顺序、输入分压、额定功耗及断电泄漏。按原生重开证据复核时须绑定同一份设计和全部物理端点，避免电气计算与实际图纸脱节。计算必须采用容差不利方向，禁止以典型值代替极限。验证范围由声明的模型和条件限定，未测瞬态和实板功能保留待审。

## 两步复核

在仓库根目录使用 Python 3.11+。先从供应商规格和独立连接清单编写约束，再与[多页设计](folio.md)对比。PowerShell 变量分别指向约束 JSON、多页设计 JSON 和完整、已关闭的原生生成目录。两次检查均离线运行。

```powershell
python -B -X utf8 -S -m unittest tests.test_electrical -q
$check = @('electrical', $rules, '--design', $design, '--json')
python -B -X utf8 -S -m copperpact @check
python -B -X utf8 -S -m copperpact @check --drawing $drawing
```

首行应退出 0。后两行若命中约束或料号、端点、参数不符，退出 1。数据不完整、模型不支持或原生凭据失效时退出 2。退出 5 表示声明的检查未检出冲突，仍需审核。查看 `checks` 内的 `computed`、`margins` 和 `failed`，任何负余量均冲突。比较使用有理数，显示值四舍五入。始终返回 `release_allowed=false`。

未提供 `--drawing` 时只核对设计清单。提供目录后还核对原生工程指纹、完整重开记录、规格中的两端元件料号、标称值和初始公差。原生库缺少数值、单位无法解析或工程已变化时停止。保留失败目录，修正原始资料，再用新回读证据重跑。手工保存的工程另用[多页保护](folio-guard.md)比对。

## 约束文件

- `schema` 固定为 `copperpact.electrical.v1`。提供相同的 `project_id` 和独立编制的 `parts`，每个物理位号列出料号 `code` 及全部脚号到网络的 `pins`，空接用 null。保留设计中不参与计算的器件。
- `values` 以两端元件位号为键，每项含 `unit`（ohm 或 nF）、`nominal`、`initial_ppm`、`drift_ppm`。漂移填入整个设计温区的最大附加误差。每个元件的误差上限为初始公差与漂移之和。
- `rules` 为非空有序数组。每条含唯一 `id`、`kind` 和 `source`。来源写明手册版本、表号、工作模式、温度和额外假设。先定义反馈电源，再引用该电源。`pending` 为尚缺证据的字符串数组。
- 量值用非负整数，区间用从小到大的两个值。后缀 uv、na、uw、mohm、us 分别表示微伏、纳安、微瓦、毫欧、微秒，ppm 表示百万分比。物理端点写为 `位号.脚号`。

| kind | 必填参数 | 计算边界 |
|---|---|---|
| feedback | rail、sense、return、top、bottom、reference_uv、bias_na、window_uv | 核对上下臂网络。基准区间乘以 1 加上下臂电阻比，再叠加双向最大偏置电流与最大上臂电阻之积。与目标窗两侧分别比较。 |
| supervisor | rail、falling_uv、hysteresis_ppm、operating_min_uv、reserve_uv | 下降门限下界应覆盖最低运行电压。用门限上界乘以 1 加最大迟滞比例，检查电源下界扣除释放门限和预留量后的余量。 |
| logic | rail、high_min_uv、low_max_uv、high_ratio_ppm、low_ratio_ppm | 对电源比例型门限，分别取最高供电下的高门限与最低供电下的低门限。 |
| dissipation | resistor、peak_uv、allowed_uw | 按电阻最小值计算电压平方除以电阻值。允许功耗需先按环境与封装降额。 |
| divider | series、upper、lower、bleed、switch、full_scale_uv、switch_mohm、clamp_na、on_na、off_na、range_uv、off_max_uv | 输入依次过限流和上臂，再由下臂分压。开关端点对连接分压点和泄放端。枚举四个电阻、导通电阻、限流后非负钳位漏电及分压点双向漏电的极端组合。断电按最大漏电乘以最大泄放电阻筛查。 |
| sequence | up、down、required、blank、delays、us_per_nf、timer_ppm、paths | 比较使能列表与独立顺序，关闭须逆序。paths 按受控电源列出控制和返回路径的同网端点对。每级一个公共消隐时长，级间延时电容依次给出。末次检查时间为消隐时间乘级数再加全部间隔。末次关断时间只累加间隔。 |

时序模型只适用于上述控制方式。程序可查端点连通与顺序，无法从脚号推断控制器内部状态、PG 极性或储能。常供域、反灌、失电保持时间、控制与测量点的差异须独立核实。输入模型只估算指定满量程和断电点。钳位残压、上电过渡、采样建立、隔离间距、浪涌和脉冲热量均需额外证据。通过静态检查不能替代上板测量。
