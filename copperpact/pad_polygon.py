"""Exact validation of a single straight-edged contour and its independent anchor."""

from fractions import Fraction
from math import isfinite


_MAX_EDGES = 256


def _require(ok, message):
    if not ok:
        raise ValueError("多边形焊盘" + message)


def _cross(a, b, p):
    return (b[0]-a[0])*(p[1]-a[1]) - (b[1]-a[1])*(p[0]-a[0])


def _box(points):
    x, y = zip(*points)
    return [min(x), min(y), max(x), max(y)]


def _extent(box):
    return [box[2]-box[0], box[3]-box[1]]


def _contour(points, anchor):
    """Use integer or rational predicates, including the boundary of a concavity."""
    _require(points[0] == points[-1] and len(set(map(tuple, points[:-1]))) == len(points)-1,
             "未闭合或顶点重复")
    edges = list(zip(points, points[1:]))
    boxes = [_box(pair) for pair in edges]
    turns = []
    x, y = anchor
    inside = False
    for i, (a, b) in enumerate(edges):
        prev = edges[i-1][0]
        turn = _cross(prev, a, b)
        _require(turn or (a[0]-prev[0])*(b[0]-a[0]) + (a[1]-prev[1])*(b[1]-a[1]) > 0,
                 "相邻边折返")
        turns.append((turn > 0) - (turn < 0))
        l, low, r, high = boxes[i]
        side = _cross(a, b, anchor)
        _require(side or not (l <= x <= r and low <= y <= high), "锚点在边上")
        # A horizontal ray counts each shared vertex on only one incident edge.
        if (a[1] > y) != (b[1] > y) and (side > 0) == (b[1] > a[1]):
            inside = not inside
        for j in range(i+2, len(edges) if i else len(edges)-1):
            u, bottom, v, top = boxes[j]
            if r < u or v < l or high < bottom or top < low:
                continue
            c, d = edges[j]
            _require(_cross(a, b, c)*_cross(a, b, d) > 0 or
                     _cross(c, d, a)*_cross(c, d, b) > 0, "自交或非邻边接触")
    _require(inside, "锚点不在铜面内部")
    area = sum(a[0]*b[1]-a[1]*b[0] for a, b in edges)
    _require(area, "轮廓退化")
    return area > 0, turns


def _point(p):
    return (type(p) is list and len(p) == 2 and
            all(type(v) is int and abs(v) < 10**7 for v in p))


def bounds(pad):
    """Return the actual axis-aligned extent in the coordinate system of pad.at."""
    _require(type(pad) is dict and pad.get("shape") == "polygon"
             and type(pad.get("drill")) is int and pad["drill"] == 0, "形状或孔径无效")
    points = pad.get("polygon")
    _require(type(points) is list and 4 <= len(points) <= _MAX_EDGES+1
             and all(_point(p) for p in points) and _point(pad.get("at"))
             and _point(pad.get("size")), "要求有界的整数微米点列、锚点与尺寸")
    box = _box(points)
    _require(_extent(box) == pad["size"], "外廓尺寸不符")
    _contour(points, pad["at"])
    return box


def _mil(value):
    _require(type(value) in (int, float) and abs(value) < 1_000_000 and isfinite(value),
             "原始坐标或尺寸无效")
    return Fraction(str(value))


def from_mil(path, anchor, observed_size):
    """Convert one native footprint path without silently repairing lost detail."""
    _require(type(path) is list and 9 <= len(path) <= 2*(_MAX_EDGES+1)+1
             and len(path) % 2 == 1 and path[2] == "L", "要求单条闭合直线轮廓")
    xy = [_mil(v) for v in path[:2] + path[3:]]
    points = list(zip(xy[::2], xy[1::2]))
    at = [_mil(v) for v in anchor]
    _require(_extent(_box(points)) == [_mil(v) for v in observed_size], "原始跨度与重开尺寸不符")
    winding = _contour(points, at)

    def convert(point):
        return [round(v*127/5) for v in point]

    polygon = [convert(p) for p in points]
    at = convert(at)
    size = _extent(_box(polygon))
    _require(all(_point(p) for p in [at, size, *polygon]), "转换后超出微米范围")
    _require(_contour(polygon, at) == winding, "舍入后轮廓转向改变")
    return dict(shape="polygon", drill=0, at=at, polygon=polygon, size=size)
