"""Independent local coordinates, arc samples and malformed native records."""

from copy import deepcopy
import json
from math import cos, pi, sin, hypot
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from copperpact import footprint_ink
from copperpact.footprint_ink import fit


def stroke(uid, path, width=4):
    return ("POLY", uid, dict(layerId=3, locked=False, width=width, path=path,
                              polyType="NORMAL", zIndex=9))


def marker(uid, path):
    return ("FILL", uid, dict(layerId=3, locked=False, width=.2, path=[path], fillStyle="SOLID"))


def frame():
    corners = [(-20, -12), (20, -12), (20, 12), (-20, 12), (-20, -12)]
    return [stroke("line"+str(i), [*a, "L", *b]) for i, (a, b) in enumerate(zip(corners, corners[1:]))]


def run(rows, pads, **changes):
    return fit(rows, pads, **dict(dict(width=180, gap=170, mask=55), **changes))


class FootprintTests(unittest.TestCase):
    def test_exact_boundary_and_unmodified_ink(self):
        rows = [stroke("edge", [-10, 20, "L", 10, 20], 10)]
        # 508 microns to the centreline, 131 to the pad edge, 50 expansion and 127 radius.
        pad = [[-100, -50, 100, 131]]
        out, box = run(rows, pad, gap=200, mask=50)
        self.assertEqual(out, rows)
        self.assertEqual(box, [-381, 381, 381, 635])
        self.assertNotEqual(run(rows, pad, gap=201, mask=50)[0], rows)
        self.assertNotEqual(run(rows, pad, gap=200, mask=51)[0], rows)
        out[0][2]["path"][0] = 40
        self.assertEqual(rows[0][2]["path"][0], -10)

    def test_connected_frame_and_independent_ink(self):
        rows = frame() + [stroke("distant", [-30, 90, "L", 40, 90], 10)]
        pads = [[-410, -185, 410, 185]]
        before = deepcopy((rows, pads))
        out, box = run(rows, pads)
        self.assertEqual((rows, pads), before)
        self.assertEqual(out[-1], rows[-1])
        self.assertEqual(len(out), len(rows))
        for i, (kind, uid, obj) in enumerate(out[:4]):
            self.assertEqual((kind, uid), rows[i][:2])
            self.assertEqual(obj["zIndex"], 9)
            path = obj["path"]
            self.assertEqual(path[:2], out[(i+3) % 4][2]["path"][-2:])
            radius = obj["width"]*12.7
            self.assertGreaterEqual(radius, 90)
            axis = 1 if i % 2 == 0 else 0
            self.assertEqual(path[axis], path[axis+3])
            clearance = abs(path[axis]*25.4)-(185 if axis else 410)-55-radius
            self.assertGreaterEqual(clearance, 170)
            self.assertLessEqual(box[0], path[0]*25.4-radius)
            self.assertGreaterEqual(box[2], path[0]*25.4+radius)
        self.assertEqual(run(out, pads), (out, box))

    def test_sample_both_arc_directions_and_endpoints(self):
        for start, angle, end in (([20, 10], 90, [10, 20]), ([10, 20], -90, [20, 10])):
            rows = [stroke("corner", [*start, "ARC", angle, *end], 10),
                    stroke("side", [20, 10, "L", 20, -10], 10)]
            out, box = run(rows, [[-400, -360, 400, 360]])
            path = out[0][2]["path"]
            self.assertEqual(path[2:4], ["ARC", angle])
            self.assertEqual(path[:2] if angle > 0 else path[-2:], out[1][2]["path"][:2])
            dx, dy = path[0]-start[0], path[1]-start[1]
            self.assertAlmostEqual(path[4]-end[0], dx)
            self.assertAlmostEqual(path[5]-end[1], dy)
            # Hand-constructed quarter circle about (10,10), radius 10 mil.
            for i in range(101):
                theta = i*pi/200
                x = (10+dx+10*cos(theta))*25.4
                y = (10+dy+10*sin(theta))*25.4
                r = out[0][2]["width"]*12.7
                self.assertGreaterEqual(hypot(max(x-455, 0), max(y-415, 0))-r, 170)
                self.assertGreaterEqual(min(x-box[0], y-box[1], box[2]-x, box[3]-y), r)

    def test_arc_interior_and_fill_are_measured(self):
        # The upper half circle reaches 508 um even though both endpoints are at y=0.
        rows = [stroke("wide", [20, 0, "ARC", 180, -20, 0], 10)]
        clean, box = run(rows, [[-60, 1500, 60, 1700]])
        self.assertEqual(clean, rows)
        self.assertGreaterEqual(box[3], 635)
        shifted, _ = run(rows, [[-60, 720, 60, 850]])
        self.assertNotEqual(shifted[0][2]["path"], rows[0][2]["path"])
        enclosed = marker("large", [-60, -60, "L", 60, -60, 60, 60, -60, 60, -60, -60])
        with self.assertRaises(ValueError):
            run([enclosed], [[-80, -80, 80, 80]])

    def test_filled_mark_translates_as_one_and_stays_near_its_pad(self):
        rows = [marker("round", [10, 0, "ARC", -180, 20, 0, "ARC", -180, 10, 0])]
        pads = [[-1200, -200, -600, 200], [600, -200, 1200, 200]]
        out, box = run(rows, pads)
        old, new = rows[0][2], out[0][2]
        self.assertEqual(new["width"], old["width"])
        p, q = old["path"][0], new["path"][0]
        self.assertEqual(p[2:4]+p[6:8], q[2:4]+q[6:8])
        self.assertEqual(q[:2], q[-2:])
        self.assertAlmostEqual(q[4]-q[0], 10)
        self.assertEqual(q[1], q[5])
        self.assertGreater(q[0]+q[4], 0)
        self.assertLessEqual(box[2], 600-55-170)
        self.assertEqual(run(out, pads), (out, box))

    def test_ambiguous_mark_is_not_reassigned(self):
        rows = [marker("diamond", [0, 2, "L", 2, 0, 0, -2, -2, 0, 0, 2])]
        pads = [[-420, -100, -200, 100], [200, -100, 420, 100]]
        with self.assertRaisesRegex(ValueError, "标记"):
            run(rows, pads)

    def test_thin_interrupted_rails_keep_their_endpoints(self):
        rows = [stroke("base", [-42, -26, "L", 42, -26]),
                stroke("left", [-42, -26, "L", -42, -10]),
                stroke("right", [42, -26, "L", 42, -10]),
                stroke("short", [42, -1, "L", 42, 1])]
        pads = [[-1500, -500, -940, 500], [940, -500, 1500, 500]]
        out, _ = run(rows, pads)
        self.assertEqual([uid for _, uid, _ in out], [uid for _, uid, _ in rows])
        base, left, right, short = [body["path"] for _, _, body in out]
        self.assertEqual(base[:2], left[:2])
        self.assertEqual(base[-2:], right[:2])
        self.assertEqual(short[0], right[0])
        self.assertLess(short[1], short[-1])
        self.assertLess(left[0], 0)
        self.assertGreater(right[0], 0)
        self.assertGreaterEqual(940-right[0]*25.4-55-out[2][2]["width"]*12.7, 170)

    def test_reject_lock_bad_paths_and_ambiguous_identity(self):
        good = stroke("k", [1, 3, "L", 2, 3])
        for rows in ([good, good], [(*good[:2], dict(good[2], locked=True))],
                     [(*good[:2], dict(good[2], layerId=4))],
                     [(*good[:2], dict(good[2], width=True))],
                     [marker("open", [5, 5, "L", 1, 2, 4, 1])],
                     [marker("crossed", [0, 0, "L", 2, 2, 2, 0, 0, 2, 0, 0])],
                     [stroke("bad", [1, 2, "ARC", 360, 0, 5])],
                     [stroke("zero", [0, 0, "L", 0, 0])],
                     [stroke("nan", [1, 2, "L", float("nan"), 2])],
                     [stroke("short", [1, 2, "ARC", 90, 0])],
                     [stroke("spline", [1, 2, "S", 3, 4])]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                run(rows, [[900, 900, 1100, 1100]])
        for invalid in ([], [[1, 1, 3, 1]], [[0, 0, True, 1]]):
            with self.assertRaises(ValueError):
                run([good], invalid)
        for options in (dict(width=0), dict(mask=-1), dict(gap=1.0)):
            with self.assertRaises(ValueError):
                run([good], [[0, 1, 2, 3]], **options)

    def test_impossible_keeps_the_original(self):
        rows = frame()
        before = deepcopy(rows)
        with self.assertRaises(ValueError):
            run(rows, [[-3500, -3000, 3500, 3000]])
        self.assertEqual(rows, before)

    def test_changed_input_without_assets(self):
        rows = [(k, "renamed-"+uid, obj) for k, uid, obj in frame()]
        pads = [[-520, -260, 340, 230]]
        opts = dict(width=153, mask=48, gap=211)
        expected = run(rows, pads, **opts)
        self.assertNotEqual(expected, run(rows, pads))
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp, "copperpact")
            package.mkdir()
            for name in ("__init__.py", "footprint_ink.py", "board_silk.py", "board_layers.py"):
                shutil.copyfile(Path(footprint_ink.__file__).parent / name, package / name)
            program = ("import sys, json; from copperpact.footprint_ink import fit; "
                       "r,p,o=json.load(sys.stdin); print(json.dumps(fit(r,p,**o)))")
            result = subprocess.run([sys.executable, "-B", "-E", "-X", "utf8", "-S", "-c", program],
                                    input=json.dumps([rows, pads, opts]), cwd=tmp, encoding="utf8",
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), json.loads(json.dumps(expected)))
