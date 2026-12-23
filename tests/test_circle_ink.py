"""Independent centreline and inset-joint checks, using only original local geometry."""
from copy import deepcopy
from math import cos, hypot, pi, sin
import unittest
from unittest.mock import patch

from copperpact import ink_output
from copperpact.board_silk import _parse
from copperpact.footprint_ink import fit


def stroke(key, path, width=7):
    return ("POLY", key, dict(layerId=3, locked=False, width=width,
                              path=path, polyType="NORMAL", zIndex=17))


def frame():
    return [
        stroke("south", [-80, -44, "L", 80, -44]),
        stroke("east", [80, -44, "L", 80, 44]),
        stroke("north", [80, 44, "L", -80, 44]),
        stroke("upper", [-80, 44, "L", -80, 12]),
        stroke("notch", [-80, 12, "ARC", -180, -80, -12]),
        stroke("lower", [-80, -12, "L", -80, -44]),
        stroke("overlap", [-18, -44, "L", 18, -44]),
        stroke("index", ["CIRCLE", 42, -27, 6], 10),
    ]


def pads():
    return [[x-180, y-570, x+180, y+570] for x in (-1200, -400, 400, 1200)
            for y in (-1800, 1800)]


def move(x, y):
    return 11-y, 3+x


def variant():
    rows = []
    for kind, key, body in frame():
        path = body["path"]
        if path[0] == "CIRCLE":
            path[1:3] = move(*path[1:3])
        else:
            path[:2] = move(*path[:2])
            path[-2:] = move(*path[-2:])
        rows.append((kind, "other."+key, body))
    # Rotate then translate the array by (11,3) mil, rounding to the nearest micron.
    openings = [[279-t, 76+l, 279-b, 76+r] for l, b, r, t in pads()]
    return rows, openings


class CircleInk(unittest.TestCase):
    def test_clean_native_circle_stays_native(self):
        original = [stroke("ring", ["CIRCLE", 0, 0, 10], 4)]
        # Window starts at 465 um, 160.2 um clear of the outside of the stroke.
        result, box = fit(original, [[-90, 520, 90, 900]], width=100, gap=155, mask=55)
        self.assertEqual(result, original)
        for side in box:
            self.assertGreaterEqual(abs(side), 304.8)
            self.assertLessEqual(abs(side), 306)
        # A small central window within the ring should not count as filled ink.
        result, _ = fit(original, [[-10, -10, 10, 10]], width=100, gap=155, mask=10)
        self.assertEqual(result, original)

    def test_moved_ring_preserves_both_halves_and_meets_clearance(self):
        original = [stroke("mark", ["CIRCLE", 0, 0, 10], 4)]
        before = deepcopy(original)
        windows = [[-90, 520, 90, 900]]
        result, box = fit(original, windows, width=160, gap=185, mask=55)
        self.assertEqual(before, original)
        kind, key, ink = result[0]
        self.assertEqual((kind, key, ink["zIndex"]), ("POLY", "mark", 17))
        path = ink["path"]
        self.assertEqual(len(path), 10)
        self.assertEqual(path[2:4], ["ARC", 180])
        self.assertEqual(path[6:8], ["ARC", 180])
        self.assertEqual(path[:2], path[-2:])
        self.assertEqual(path[0]-path[4], 20)
        self.assertEqual(path[1], path[5])
        self.assertLess(path[1], 0)
        cx, cy = (path[0]+path[4])*12.7, path[1]*25.4
        pen = ink["width"]*12.7
        self.assertGreaterEqual(pen, 80)
        self.assertLess(pen, 254)
        for j in range(360):
            theta = j*pi/180
            x, y = cx+254*cos(theta), cy+254*sin(theta)
            self.assertGreaterEqual(hypot(max(0, abs(x)-145), max(465-y, 0))-pen, 185)
            self.assertGreaterEqual(min(x-box[0], box[2]-x, y-box[1], box[3]-y), pen)
        self.assertEqual((result, box), fit(result, windows, width=160, gap=185, mask=55))

    def test_notch_preserves_radius_joints_overlap_and_pin_side(self):
        for rows, windows, axis, gap in [(frame(), pads(), 1, 170), (*variant(), 0, 192)]:
            before = deepcopy(rows)
            out, box = fit(rows, windows, width=180, gap=gap, mask=55)
            self.assertEqual(rows, before)
            self.assertEqual([r[:2] for r in out], [r[:2] for r in rows])
            paths = [obj["path"] for _, _, obj in out]
            for i in range(6):
                self.assertEqual(paths[i][-2:], paths[(i+1) % 6][:2])
            self.assertEqual(paths[4], rows[4][2]["path"])
            self.assertEqual(paths[6][axis], paths[0][axis])
            self.assertEqual(paths[6][axis+3], paths[0][axis])
            self.assertEqual(paths[7][2:4]+paths[7][6:8], ["ARC", 180]*2)
            self.assertAlmostEqual(paths[7][0]-paths[7][4], 12)
            self.assertEqual(out[7][2]["width"], 10)
            # The pad edge nearest the centre lies 1230 um from the array axis.
            pivot = 0 if axis == 1 else 279
            for i in (0, 2):
                side = abs(paths[i][axis]*25.4-pivot)
                self.assertGreaterEqual(1230-55-side-out[i][2]["width"]*12.7, gap)
            cx = (paths[7][0]+paths[7][4])*12.7
            cy = paths[7][1]*25.4
            position = (cx, cy)[axis]
            self.assertGreater((position-pivot)*(paths[0][axis]*25.4-pivot), 0)
            self.assertGreater(abs(paths[0][axis]*25.4-position), 11*25.4+90)
            self.assertEqual((out, box), fit(out, windows, width=180, gap=gap, mask=55))

    def test_both_half_arcs_are_required_in_the_plot(self):
        rows = [stroke("round", ["CIRCLE", 0, 0, 10], 4)]
        result, _ = fit(rows, [[-100, 1200, 100, 1600]], width=160, gap=160, mask=55)
        board = dict(parts=[dict(ref="P8", at=[1000, 2000], rotation=0)])
        entry = dict(kind="POLY", id="round", footprint="body", refs=["P8"], after=result[0][2])
        plan = dict(bindings=[dict(ref="P8", footprint="body")], changes=[entry])
        # Centre (1,2) mm, radius .254 mm. The 6.300 mil stroke is .16002 mm.
        header = (b"G04 Layer: TopSilkscreenLayer*\n%FSLAX45Y45*%\n%MOMM*%\n"
                  b"%ADD10C,0.16002*%\nG75*\nG54D10*\nG01X125400Y200000D02*\n")
        top = b"G03X74600Y200000I-25400J0D01*\n"
        bottom = b"G03X125400Y200000I25400J0D01*\n"

        def check(data):
            gto = _parse(data + b"M02*", "GTO")
            with patch.object(ink_output, "_read_layers", return_value={"GTO": gto}):
                return ink_output.check_changes(board, b"", plan)

        self.assertEqual(check(header+top+bottom), 2)
        for bad in (header+top, header+top+bottom.replace(b"G03", b"G02"),
                    header.replace(b"0.16002", b"0.19002")+top+bottom):
            with self.assertRaisesRegex(ValueError, "GTO"):
                check(bad)

    def test_refuse_invalid_primitive_and_loss_of_centre(self):
        bad = (["CIRCLE"], ["CIRCLE", 0, 0, -1], ["CIRCLE", 0, 0, 0],
               ["CIRCLE", 3, 9, 5, "L", 4, 5], ["CIRCLE", 0, True, 7],
               ["CIRCLE", float("inf"), 3, 7], ["CIRCLE", 0, 0, 2])
        for path in bad:
            with self.subTest(path=path), self.assertRaises(ValueError):
                fit([stroke("bad", path, 4)], pads(), width=150, gap=160, mask=53)
        with self.assertRaisesRegex(ValueError, "中心"):
            fit([stroke("thin", ["CIRCLE", 48, 60, 3], 4)], pads(), width=160, gap=160, mask=53)
        # Floating-point subtraction of (x+r) - (x-r) can exceed 2*r slightly.
        with self.assertRaisesRegex(ValueError, "中心"):
            fit([stroke("shut", ["CIRCLE", 23.1, 0, 1.1], 2.2)], pads(), width=40, gap=160, mask=53)
        for field in (dict(locked=True), dict(layerId=4), dict(polyType="CUTOUT")):
            kind, key, body = stroke("k", ["CIRCLE", 5, 0, 10])
            with self.assertRaises(ValueError):
                fit([(kind, key, dict(body, **field))], pads(), width=160, gap=160, mask=53)

    def test_equally_near_or_blocked_retains_source(self):
        for windows in ([[-610, -200, -370, 200], [370, -200, 610, 200]],
                        [[-1500, -1500, 1500, 1500]]):
            rows = [stroke("index", ["CIRCLE", 0, 0, 10])]
            before = deepcopy(rows)
            with self.assertRaises(ValueError):
                fit(rows, windows, width=160, gap=185, mask=55)
            self.assertEqual(rows, before)
