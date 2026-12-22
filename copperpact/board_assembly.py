"""Review the BOM and placement list against a board and independent assembly data."""

import csv
from hashlib import sha256
from io import StringIO
import re

from .contract import digest, fields, string


_BOM = ("Designator", "Code", "Footprint", "MPN", "Quantity", "Assembly", "Package", "Manufacturer")
_CPL = ("Designator", "Mid X", "Mid Y", "Layer", "Rotation")
_IDENTITY = ("code", "footprint", "mpn", "assembly", "package", "manufacturer")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _ints(values, length=2):
    _require(type(values) is list and len(values) == length and
             all(type(x) is int and abs(x) < 10_000_000 for x in values), "需要整数微米坐标")
    return values


def _angle(angle):
    _require(type(angle) is int and angle in (0, 90, 180, 270), "需要逆时针直角方向")
    return angle


def _absolute(origin, angle, offset, side):
    # The independent drawing uses a top-side zero pose. Reflect before turning.
    x, y = offset
    if side == "Bottom":
        x = -x
    a, b = [(x, y), (-y, x), (-x, -y), (y, -x)][angle // 90]
    return [origin[0]+a, origin[1]+b]


def _delta(point, origin):
    return [point[0]-origin[0], point[1]-origin[1]]


def _near(a, b, tolerance):
    dx, dy = _delta(a, b)
    return dx*dx + dy*dy <= tolerance*tolerance


def _inside(box, point, size=(0, 0)):
    return all(2*lo+d <= 2*v <= 2*hi-d for lo, hi, v, d in zip(box[:2], box[2:], point, size))


def _table(cam, name, header):
    raw = cam.get(name)
    _require(type(raw) is bytes, "缺少装配文件 " + name)
    try:
        rows = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        _require(tuple(next(rows, ())) == header, "表头不符")
        result = {}
        for row in rows:
            _require(len(row) == len(header), f"第 {rows.line_num} 行列数错误")
            ref = row[0]
            string(ref)
            _require(ref not in result, "重复位号 " + ref)
            result[ref] = dict(zip(header, row))
        return result
    except (ValueError, csv.Error) as exc:
        raise ValueError(f"{name} {exc}") from exc


def _microns(text, ref):
    match = re.fullmatch(r"(-?)([0-9]{1,4})(?:\.([0-9]{1,3}))?", text)
    _require(match, "cpl.csv 坐标须为毫米，至多三位小数 " + ref)
    value = int(match[2])*1000 + int((match[3] or "").ljust(3, "0"))
    return -value if match[1] else value


def _index(rows, external):
    _require(type(rows) is list and (rows or external), "需要装配物料列表")
    parts = {}
    for row in rows:
        _require(type(row) is dict, "装配物料格式无效")
        if external:
            fields(row, {"ref", *_IDENTITY, "rotation", "origin", "pickup", "pin1"}
                   | (row.keys() & {"side"}))
        for key in ("ref", *_IDENTITY):
            if not external and key in ("package", "manufacturer") and row.get(key, "") == "":
                continue
            string(row.get(key))
        ref = row["ref"]
        _require(ref not in parts and row["assembly"] in ("smd", "pth"), "位号重复或装配类型无效 " + ref)
        side = row.get("side", "Top")
        _require(side in ("Top", "Bottom") and (side == "Top" or row["assembly"] == "smd"),
                 "装配面无效或通孔器件未顶装 " + ref)
        _angle(row.get("rotation"))
        if external:
            _ints(row["origin"])
            _ints(row["pin1"])
            if row["assembly"] == "smd":
                _ints(row["pickup"])
            else:
                _require(row["pickup"] is None, "通孔件不应指定吸取点 " + ref)
        else:
            _ints(row.get("at"))
            l, b, r, t = _ints(row.get("box"), 4)
            _require(l < r and b < t, "器件外廓无效 " + ref)
        parts[ref] = row
    return parts


def _basis(reference):
    if reference is None:
        return {}, 0
    fields(reference, ("schema", "source", "unit", "tolerance", "parts"))
    _require(reference["schema"] == "copperpact.assembly.v1" and reference["unit"] == "um",
             "不支持的装配基准版本或单位")
    string(reference["source"], 4000)
    tolerance = reference["tolerance"]
    _require(type(tolerance) is int and 0 <= tolerance < 10_000_000, "装配公差须为非负整数微米")
    return _index(reference["parts"], True), tolerance


def _pads(board, parts):
    indexed = {ref: {} for ref in parts}
    outlines = {}
    _require(type(board.get("pads")) is list, "缺少焊盘表")
    for pad in board["pads"]:
        _require(type(pad) is dict, "焊盘记录无效")
        ref, pin = pad.get("ref"), pad.get("pin")
        string(ref)
        string(pin)
        _require(ref in indexed and pin not in indexed[ref], "焊盘位号未知或脚号重复 " + ref + "." + pin)
        _ints(pad.get("at"))
        _require(min(_ints(pad.get("size"))) > 0 and type(pad.get("drill")) is int
                 and 0 <= pad["drill"] < min(pad["size"]), "焊盘尺寸或孔径错误 " + ref + "." + pin)
        _require("side" not in pad, "焊盘板面由器件决定 " + ref + "." + pin)
        w, h = pad["size"]
        shape = pad.get("shape", "circle" if pad["drill"] else "rect")
        if shape == "polygon":
            from .pad_polygon import bounds as polygon_bounds
            outlines[ref, pin] = polygon_bounds(pad)
        else:
            _require("polygon" not in pad and (shape == "rect" or (shape == "circle" and w == h)
                     or (shape == "oval" and w != h)), "焊盘形状或尺寸无效 " + ref + "." + pin)
        indexed[ref][pin] = pad
    return indexed, outlines


def inspect_assembly(board, cam, reference=None):
    """Compare observed tables and placement data without re-exporting any design files."""
    _require(type(board) is dict and board.get("unit") == "um" and type(cam) is dict,
             "需要微米板级记录及装配文件")
    _require(board.get("status", "review_required") == "review_required"
             and board.get("release_allowed", False) is False, "需要待复核的板级记录")
    bounds = _ints(board.get("board"), 4)
    _require(bounds[:2] == [0, 0] and min(bounds[2:]) > 0, "板框须以左下角为原点")
    parts = _index(board.get("parts"), False)
    pads, outlines = _pads(board, parts)
    basis, tolerance = _basis(reference)
    bom = _table(cam, "bom.csv", _BOM)
    cpl = _table(cam, "cpl.csv", _CPL)
    issues, pending, details = [], [], []

    def mismatch(ref, check, expected, actual):
        issues.append(dict(ref=ref, check=check, expected=expected, actual=actual))

    smd = {ref for ref, row in parts.items() if row["assembly"] == "smd"}
    for name, actual, expected in (("bom", bom.keys(), parts.keys()), ("cpl", cpl.keys(), smd)):
        for ref in sorted(actual ^ expected):
            mismatch(ref, name+".present", ref in expected, ref in actual)
    for ref in sorted(basis.keys()-parts.keys()):
        mismatch(ref, "reference.present_on_board", True, False)
    for ref in sorted(parts):
        part, contacts, wanted = parts[ref], pads[ref], basis.get(ref)
        origin, box, angle = part["at"], part["box"], part["rotation"]
        side = part.get("side", "Top")
        layer = part.get("layer", side)
        if layer != side and not (type(layer) is int and layer == (1 if side == "Top" else 2)):
            mismatch(ref, "geometry.layer", side, layer)
        if not (_inside(bounds, box[:2]) and _inside(bounds, box[2:]) and _inside(box, origin)):
            mismatch(ref, "geometry.origin_or_box", "inside", dict(origin=origin, box=box))
        for pin, pad in contacts.items():
            outline = outlines.get((ref, pin))
            if outline is not None:
                if not (_inside(box, outline[:2]) and _inside(box, outline[2:])):
                    mismatch(ref, "geometry.pad."+pin, box, dict(at=pad["at"], bounds=outline))
            elif not _inside(box, pad["at"], pad["size"]):
                mismatch(ref, "geometry.pad."+pin, box, dict(at=pad["at"], size=pad["size"]))
            if bool(pad["drill"]) != (ref not in smd):
                mismatch(ref, "geometry.drill."+pin, part["assembly"], pad["drill"])
        first = contacts.get("1", {}).get("at")
        if first is None:
            mismatch(ref, "geometry.pin1", True, False)
        if ref in bom:
            if bom[ref]["Quantity"] != "1":
                mismatch(ref, "bom.quantity", "1", bom[ref]["Quantity"])
            for key, column in zip(_IDENTITY, ("Code", "Footprint", "MPN", "Assembly",
                                               "Package", "Manufacturer"), strict=True):
                if bom[ref][column] != part.get(key, ""):
                    mismatch(ref, "bom."+key, part.get(key, ""), bom[ref][column])
        position = None
        if ref in cpl:
            row = cpl[ref]
            position = [_microns(row[k], ref) for k in ("Mid X", "Mid Y")]
            if row["Layer"] != side:
                mismatch(ref, "cpl.layer", side, row["Layer"])
            if row["Rotation"] != str(angle):
                mismatch(ref, "cpl.rotation", str(angle), row["Rotation"])
            if not _inside(box, position):
                mismatch(ref, "cpl.outside", box, position)

        # Envelope centres are diagnostic only. They are not evidence of a nozzle contact point.
        center = [(box[i]+box[i+2])/2 for i in (0, 1)]
        detail = dict(ref=ref, assembly=part["assembly"], side=side, origin=origin, rotation=angle,
                      envelope_center=center, envelope_offset=_delta(center, origin),
                      pin1=first, pin1_offset=_delta(first, origin) if first else None,
                      cpl=position, cpl_offset=_delta(position, origin) if position else None)
        details.append(detail)
        if wanted is None:
            pending.append(dict(ref=ref, checks=["identity", "origin", "side", "rotation", "pin1"] +
                                (["pickup"] if ref in smd else [])))
            if ref in smd and position and position != origin:
                mismatch(ref, "cpl.origin", origin, position)
            continue
        for key in (*_IDENTITY, "rotation"):
            if part.get(key) != wanted[key]:
                mismatch(ref, "reference."+key, wanted[key], part.get(key))
        expected_side = wanted.get("side", "Top")
        if side != expected_side:
            mismatch(ref, "reference.side", expected_side, side)
        if not _inside(bounds, wanted["origin"]) or not _near(origin, wanted["origin"], tolerance):
            mismatch(ref, "reference.origin", wanted["origin"], origin)
        for key, actual in (("pin1", first), ("pickup", position)):
            if wanted[key] is None or actual is None:
                continue
            target = _absolute(wanted["origin"], wanted["rotation"], wanted[key], expected_side)
            detail["expected_"+key] = target
            # Check both absolute position and offset. A shifted origin must not
            # compensate for an equal-and-opposite pin or pickup error.
            local = _absolute(origin, wanted["rotation"], wanted[key], expected_side)
            if not _inside(bounds, target) or not _near(actual, target, tolerance):
                mismatch(ref, "reference."+key, target, actual)
            elif not _near(actual, local, tolerance):
                mismatch(ref, "reference."+key+"_offset", _delta(local, origin), _delta(actual, origin))
            if key == "pin1":
                others = sorted(k for k, p in contacts.items() if k != "1" and _near(p["at"], target, tolerance))
                if others:
                    mismatch(ref, "reference.ambiguous_pin1", [], others)
    return dict(mode="offline", unit="um", release_allowed=False, board_sha256=digest(board),
                files_sha256={name: sha256(cam[name]).hexdigest() for name in ("bom.csv", "cpl.csv")},
                reference_sha256=digest(reference) if reference is not None else None,
                source=reference["source"] if reference is not None else None,
                tolerance=tolerance if reference is not None else None,
                status="rejected" if issues else "review_required", consistent=not issues,
                complete=not (issues or pending), issues=issues, unverified=pending, parts=details)
