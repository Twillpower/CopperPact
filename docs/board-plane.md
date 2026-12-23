# 双层板的连续参考铜

在板级规则 `rules` 中显式提供 `plane`。未指定时沿用普通布线。器件位置、网络、走线和过孔按当前工程求解，参考铜仅在原网络已经完整布通后加入。使用者需要给出参考网络和工艺约束。以下条件是规划器的保守几何判据，不能证明特性阻抗、回流电流分布或成品性能。

| 字段 | 约定 |
| --- | --- |
| `net` | 已布通的参考网络。至少有一个该网的插件孔或过孔可连接底面 |
| `pitch` | 正整数微米。平行铜带中心距至多为该网线宽的 80%，让相邻铜带至少搭接 20% |
| `margin` | 非负整数微米。顶面差分走线铜边之外，还要有连续底面参考铜的宽度 |
| `escape` | 非负整数微米。只在穿板端允许沿各自走线长度豁免的最大扇出距离，贴片端无豁免 |

## 几何与验收判据

使用同网、同宽、同层的直线铜带，在相邻行之间实际搭接，保留直线用于逐段原生回读和光绘核对。圆头仅用于避障，证明连续覆盖时只算两个端点之间的矩形。没有单独的可编辑覆铜区对象。移动元件、换板框或改线后需要重新规划和预览。

1. 线宽取显式分网线宽或基准线宽。优先平行于该网在底面较长的一组轴向线，改变起始相位避开同一行的已有铜线。避让板边、禁区、异网和未接插件焊盘、底贴盘、底层线及异网过孔。障碍按外接矩形加净距计算，允许保守拒绝。
2. 相邻行之间沿铜带方向的矩形重合长度至少为一个线宽。只保留有可靠穿板连接的最大连通分量，按各行中心线总长比较。实际连接至少有一条铜带覆盖同网孔中心并横跨其两侧孔环。同网导通孔的铜环由整板钻孔规则另行核验。无接点、孤立铜带、错误板面、重复、线宽或间距不符都应拒绝。最多 1000 条，超限时不截断输出。
3. 对每对差分线按实际端点重建连续路径。将插件端豁免量沿路径向内取整，剩余每条线的受保护长度至少达到请求的平行长度。两条受保护路径与[差分线](board-pair.md)核验得到的完整平行段一起取外接矩形并计入线宽和外扩，整个矩形均须连续覆盖，连两条线之间也不能有槽。按全部铜带矩形边界切分并逐片检查，不能仅检查若干采样点。避开同网穿板孔，插件孔以整个焊盘外框保守检查。
4. 原始走线单独验证连通性，加入铜带后全部参与整板几何检查。封装外形、开窗、光绘字节和实际装配仍需另验。若缺少可用接点、尺寸不适合或回流包络不能满足，调整约束并重新预览，不能把不完整的平面作为通过结果。

## 离线复核

在仓库根目录运行，使用 Python 3.11 或更高版本。测试使用独立构造的几何，不需要示例库、EDA 或模型。

```powershell
python -B -X utf8 -S -m unittest tests.test_board_plane
```

手算直线覆盖和接点，比较换网名、换线宽与步距、横纵轴交换的结果。另测移除接点、破坏铜带、禁区、同网孔、断面及过度豁免。预期退出 0。

以下 PowerShell 复核只加载必要模块。工作目录、历史工程和示例均不加入包查找路径。两种方式实测各 9 项通过，退出码均为 0。若测试失败，应保留原始规则和几何，不写工程。

```powershell
@'
from pathlib import Path
import sys, types, unittest

def load(name, file):
    mod = types.ModuleType(name)
    sys.modules[name] = mod
    exec(compile(Path(file).read_text(encoding="utf8"), file, "exec"), mod.__dict__)
    return mod
pkg = load("copperpact", "copperpact/__init__.py")
pkg.__path__ = []
for key in ("contract", "pcb_rules", "board_pair", "board_plane"):
    setattr(pkg, key, load("copperpact."+key, "copperpact/"+key+".py"))
tests = load("test_board_plane", "tests/test_board_plane.py")
run = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(tests))
raise SystemExit(not run.wasSuccessful())
'@ | python -I -B -X utf8 -S -
```
