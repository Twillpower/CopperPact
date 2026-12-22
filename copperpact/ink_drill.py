"""Read-only clearance between exported top artwork and plated via drills."""

from io import BytesIO
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .board_layers import _check, _parse as _copper
from .board_native import _drills, check_gerber
from .board_silk import _measure, _parse as _silk


def _targets(board):
    _check(type(board) is dict and board.get("unit") == "um"
           and type(board.get("vias")) is list, "需要微米板级数据和过孔表")
    targets = {}
    for via in board["vias"]:
        _check(type(via) is list and len(via) == 5, "过孔记录无效")
        net, x, y, outer, drill = via
        _check(type(net) is str and net.strip() and all(type(v) is int for v in via[1:])
               and 0 < drill < outer and (x, y) not in targets, "过孔位置重复或尺寸异常")
        targets[x, y] = net, outer, drill
    _check(not any(tuple(p["at"]) in targets for p in board["pads"]), "过孔与焊盘位置重复")
    return targets


def _disks(targets, records, index):
    # Only identity uses the whole-micrometre grid. The two exports can have
    # different sub-micrometre offsets even for the same via.
    disks = {}
    for x, y, diameter in records:
        key = round(x), round(y)
        if key not in targets:
            continue
        via = targets[key]
        _check(key not in disks and diameter is not None and round(diameter) == via[index],
               "过孔图元重复、形状或直径不符")
        center = float(x), float(y)
        owner = dict(net=via[0], at_um=list(center), diameter_um=float(diameter))
        disks[key] = center, 0, 0, float(diameter)/2, owner
    _check(disks.keys() == targets.keys(), "缺少过孔钻孔或顶面铜盘")
    return list(disks.values())


def check(gerber_bytes, board):
    """Reject drill contact. A projected copper overlap alone is advisory."""
    try:
        targets = _targets(board)
        _check(type(gerber_bytes) is bytes, "需要原生光绘 ZIP 字节")
        check_gerber(gerber_bytes, board)
        with ZipFile(BytesIO(gerber_bytes)) as archive:
            names = {name.upper(): name for name in archive.namelist()}
            top = [name for key, name in names.items() if key.endswith(".GTO")]
            _check(len(top) == 1, "顶面丝印缺失或重复")
            ink = _silk(archive.read(top[0]), "GTO")
            holes, rings = [], []
            if targets:
                table = archive.read(names["DRILL_PTH_THROUGH.DRL"])
                holes = _disks(targets, _drills(table, precise=True).elements(), 2)
                layer = next(name for key, name in names.items() if key.endswith(".GTL"))
                flashes, _ = _copper(archive.read(layer), "GTL", precise=True)
                rings = _disks(targets, ((x, y, tool[1] if tool[0] == "circle" else None)
                                         for (x, y), tool in flashes.items()), 1)
    except (BadZipFile, RuntimeError, OSError, EOFError, ZlibError, KeyError, IndexError,
            TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("过孔或光绘数据无效 · " + str(exc)) from exc

    # Reuse the guarded stroke, arc and filled-region checks with point cores.
    drill = _measure(ink, holes, *board["board"][2:])
    gap, owner = drill["min_mask_gap_um"], drill["nearest_mask"]
    if gap is not None and gap <= 0:
        raise ValueError(f"顶面丝印第 {owner['silk_line']} 行与过孔钻边净距非正 · "
                         f"{owner['net']} {owner['at_um']} · {gap} µm")
    copper = _measure(ink, rings, *board["board"][2:])
    margin = copper["min_mask_gap_um"]
    return dict(unit="um", min_via_um=gap, nearest_via=owner, min_copper_um=margin,
                nearest_copper=copper["nearest_mask"], copper_overlap=margin is not None and margin <= 0,
                arc_guard_um=drill["arc_guard_um"], release_allowed=False)
