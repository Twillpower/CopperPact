# 内层分区的顶层扇出预览

`copperpact.pcb_fanout.fanout(spec)` 只读取显式几何和请求。预览新增顶层短线与贯通过孔，不移动器件、不替换现有铜。输入的焊盘、轨迹和原孔必须来自同一版原生读回，须先复核层叠、孔型、网络、机械边界和操作权限。未获准接入的铜应作为禁区。仅支持顶层表贴焊盘、贯通焊盘、外层走线与贯通过孔，不处理盲埋孔或内层已有信号线。

## 输入

坐标与尺寸为整数微米。矩形按左下、右上坐标排列，点为二元列表。字段均必填。

| 字段 | 约定 |
| --- | --- |
| unit、board、keepouts | 单位 um、矩形板框、跨层禁铜矩形列表。槽孔、机械避让和其他禁止触及的区域应计入禁铜矩形 |
| edge、gap、min_width、step | 铜到板边和异网铜净距、最小线宽、候选步距，均为正整数 |
| via | diameter、drill、ring、clearance、pitch 分别指定过孔外径、孔径、最小单边环宽、过孔铜至焊盘或异网铜的净距、过孔最小中心距。新孔避开所有焊盘，包括同网焊盘。中心距同样适用于同网过孔，便于为其他内层保留连续铜 |
| pads | 每项 id、net、at、box、through。标识唯一，未接网络用 null，at 为中心，box 为保守外廓，through 为是否贯通的布尔值 |
| lines、vias | 现有线段逐项 net、layer、start、end、width，顶面为 1，底面为 2。贯通过孔逐项 net、center、diameter、drill |
| zones | 逐项 net、level、points，每网一个内层正交简单多边形，不重复首点。level 为从顶到下的内层序号，从 2 起算，区别于外层线段的标记 |
| requests | 按优先顺序逐项指定 pad、width、limit、share，分别表示焊盘标识、要求线宽、新增路径长度上限和复用已接入节点的新增线长上限。share 不超过 limit |

只有与同网分区边界保持足够净距的贯通节点才能作为接入点。通过同网原有线段端点及贯通节点传播接入状态。优先复用短距离内已接入的同网节点，或从请求焊盘引出到新孔。搜索有界，遇阻保留未解决项，不自动缩线宽或放宽间距。求解器只跟踪中心线端点连接，调用方须保留焊盘连接端点及分支节点。仅在焊盘边缘接触的线路需另行核对。

已经接入的连通部分不会自动补孔。share 仅限制本次新增的复用线长。已有走线到接入孔可能明显更长，多个焊盘可能共用一根细线或内层热焊盘。需实测各端到接入孔的距离并核对电流需求，再决定是否独立补孔。

## 输出与复核

结果包含 input_sha256、unit、additions、access 和 blocked。每条增量提供 pad、net、width、points，via 为终点新孔的 diameter、drill 或 null。access 列出具有到规划分区入口路径的请求焊盘，blocked 为缺少此类路径的请求焊盘。`verify_fanout(spec, additions)` 独立从输入和增量顺序复核授权、连接与间隙，不接受错误层、错网、盘中孔或越界候选。无效输入或候选抛出 ValueError。

**规划分区不代表实际导通。** 内层填充可能因避空、分裂、孤岛和窄颈而断开。必须在原生重铺后核对铜区、连接、飞线、DRC、载流能力、孔数量与回流路径。已有线宽与复用路径的载流能力需单独核查。结果状态为 review_required，release_allowed 恒为假。

在仓库根目录使用 Python 3.11 或更高版本，准备上述输入后执行。

```sh
python -B -X utf8 -S -m copperpact pcb-fanout spec.json --json
python -B -X utf8 -S -m unittest tests.test_pcb_fanout
```

预览退出 5，输入错误退出 2，文件操作失败退出 4。测试预期退出 0。出错后校正层、单位、分区和原始几何再预览，保留原工程。
