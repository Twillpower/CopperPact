"""Independent concave contours, anchors, stencil and mask expansion oracles."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from copperpact import board_cam
from copperpact.board_assembly import inspect_assembly
from copperpact.board_cam import export_cam, verify_cam
from copperpact.board_view import svg


def candidate(side="Top", angle=0, mask=43, origin=(2400, 2600)):
    x, y = origin

    def point(u, v):
        if side == "Bottom":
            u = -u
        for _ in range(angle//90):
            u, v = -v, u
        return [x+u, y+v]

    points = [point(*p) for p in [(0, 0), (1100, 0), (1100, 407), (400, 407),
                                 (400, 901), (0, 901), (0, 0)]]
    xs, ys = zip(*points)
    part = dict(ref="F8", code="abc", footprint="asymmetric", mpn="contact", package="corner",
                manufacturer="model", assembly="smd", side=side, rotation=angle, at=[x, y],
                box=[min(xs)-20, min(ys)-20, max(xs)+20, max(ys)+20])
    pad = dict(ref="F8", pin="1", shape="polygon", drill=0, at=point(137, 143), net="port",
               polygon=points, size=[901, 1100] if angle % 180 else [1100, 901])
    return dict(unit="um", board=[0, 0, 6500, 5800], rules=dict(mask=mask), parts=[part],
                pads=[pad], lines=[], vias=[])


def reference(side="Top", angle=0):
    return dict(schema="copperpact.assembly.v1", source="Drawing B4, table 1", unit="um",
                tolerance=0, parts=[dict(ref="F8", code="abc", footprint="asymmetric",
                mpn="contact", package="corner", manufacturer="model", assembly="smd",
                side=side, rotation=angle, origin=[2400, 2600], pin1=[137, 143], pickup=[0, 0])])


REGION = (b"G36*\nX2400000Y2600000D02*\nX3500000Y2600000D01*\nX3500000Y3007000D01*\n"
          b"X2800000Y3007000D01*\nX2800000Y3501000D01*\nX2400000Y3501000D01*\n"
          b"X2400000Y2600000D01*\nG37*\n")


class PolygonCamTests(unittest.TestCase):
    def test_handwritten_concavity_and_metric_perimeter(self):
        board = candidate()
        before = deepcopy(board)
        top = (b"%FSLAX46Y46*%\n%MOMM*%\n%TF.FileFunction,Copper,L1,Top*%\n"
               b"%TF.FilePolarity,Positive*%\n%LPD*%\nG01*\n"+REGION+b"M02*\n")
        files = export_cam(board)
        self.assertEqual(files["top.gtl"], top)
        self.assertIn(REGION, files["top.gtp"])
        self.assertNotIn("plated.drl", files)
        self.assertNotIn("bottom.gbp", files)
        self.assertNotIn(b"G36*", files["bottom.gbl"])
        self.assertIn(b"%TF.FilePolarity,Negative*%", files["top.gts"])
        self.assertIn(b"%ADD10C,0.086*%", files["top.gts"])
        perimeter = (b"D10*\nX2400000Y2600000D02*\nX3500000Y2600000D01*\n"
                     b"X3500000Y2600000D02*\nX3500000Y3007000D01*\n"
                     b"X3500000Y3007000D02*\nX2800000Y3007000D01*\n"
                     b"X2800000Y3007000D02*\nX2800000Y3501000D01*\n"
                     b"X2800000Y3501000D02*\nX2400000Y3501000D01*\n"
                     b"X2400000Y3501000D02*\nX2400000Y2600000D01*\n")
        self.assertIn(REGION+perimeter, files["top.gts"])
        with patch.object(board_cam, "export_cam", side_effect=AssertionError("re-export")):
            check = verify_cam(board, dict(files, **{"top.gtl": top}))
        self.assertEqual(check["counts"]["top.gts"], 7)
        self.assertFalse(check["release_allowed"])
        self.assertEqual(board, before)

    def test_no_mask_expansion_and_parameter_change(self):
        initial = export_cam(candidate())
        for mask in (0, 77):
            board = candidate(mask=mask)
            files = export_cam(board)
            self.assertEqual([k for k in initial if initial[k] != files[k]], ["top.gts"])
            self.assertIn(REGION, files["top.gts"])
            if mask:
                self.assertIn(b"C,0.154*", files["top.gts"])
            else:
                self.assertNotIn(b"%ADD", files["top.gts"])
            self.assertEqual(verify_cam(board, files)["counts"]["top.gts"], 7 if mask else 1)
            with self.assertRaisesRegex(ValueError, "top.gts"):
                verify_cam(board, initial)

    def test_both_faces_and_offsets_in_all_quarter_turns(self):
        for side, angle, anchor, corner in (
            ("Top", 0, [2537, 2743], [2800, 3007]), ("Top", 90, [2257, 2737], [1993, 3000]),
            ("Top", 180, [2263, 2457], [2000, 2193]), ("Top", 270, [2543, 2463], [2807, 2200]),
            ("Bottom", 0, [2263, 2743], [2000, 3007]), ("Bottom", 90, [2257, 2463], [1993, 2200]),
            ("Bottom", 180, [2537, 2457], [2800, 2193]), ("Bottom", 270, [2543, 2737], [2807, 3000]),
        ):
            with self.subTest(side=side, angle=angle):
                board = candidate(side, angle)
                files = export_cam(board)
                names = ("top.gtl", "top.gtp", "top.gts") if side == "Top" else (
                    "bottom.gbl", "bottom.gbp", "bottom.gbs")
                for name in names:
                    self.assertIn(f"X{corner[0]}000Y{corner[1]}000D01*".encode(), files[name])
                self.assertIn(f"F8,2.400,2.600,{side},{angle}".encode(), files["cpl.csv"])
                self.assertTrue(verify_cam(board, files)["consistent"])
                report = inspect_assembly(board, files, reference(side, angle))
                self.assertTrue(report["complete"])
                self.assertEqual(report["parts"][0]["pin1"], anchor)
                node, = ElementTree.fromstring(svg(board)).findall(".//{*}polygon")
                self.assertEqual(node.get("points").split()[3], f"{corner[0]},{corner[1]}")

    def test_anchor_near_edge_and_actual_extremes(self):
        # Its anchor is less than half the pad width from the edge. All actual copper fits.
        board = candidate(origin=(43, 250))
        files = export_cam(board)
        self.assertTrue(inspect_assembly(board, files)["consistent"])
        board["rules"]["mask"] += 1
        with self.assertRaisesRegex(ValueError, "板框"):
            export_cam(board)
        board = candidate()
        files = export_cam(board)
        board["parts"][0]["box"][2] = 3499
        report = inspect_assembly(board, files)
        self.assertEqual(report["issues"][0]["check"], "geometry.pad.1")
        self.assertEqual(report["issues"][0]["actual"]["bounds"], [2400, 2600, 3500, 3501])
        board = candidate()
        board["pads"][0]["at"][0] += 1
        self.assertEqual(export_cam(board), files)
        issue = inspect_assembly(board, files, reference())["issues"][0]
        self.assertEqual(issue["check"], "reference.pin1")

    def test_local_to_board_with_both_paste_layers(self):
        from copperpact.board_plan import plan, verify
        from tests.test_board_plan import design

        spec = design("signal", "K2", "L3")
        part = spec["parts"][0]
        part.update(side="Bottom", rotation=90, fixed=[2400, 2600], box=[-20, -20, 1120, 921])
        part["pads"][0].update(shape="polygon", at=[137, 143], size=[1100, 901],
                               polygon=[[0, 0], [1100, 0], [1100, 407], [400, 407],
                                        [400, 901], [0, 901], [0, 0]])
        before = deepcopy(spec)
        board = plan(spec)
        self.assertTrue(verify(spec, board))
        self.assertEqual(spec, before)
        self.assertEqual(board["pads"][0]["at"], [2257, 2463])
        self.assertEqual(board["pads"][0]["polygon"], [[2400, 2600], [2400, 1500], [1993, 1500],
                          [1993, 2200], [1499, 2200], [1499, 2600], [2400, 2600]])
        files = export_cam(board)
        self.assertNotIn(b"G36*", files["top.gtp"])
        self.assertIn(b"X1993000Y2200000D01*", files["bottom.gbp"])
        self.assertTrue(verify_cam(board, files)["consistent"])
        self.assertTrue(inspect_assembly(board, files)["consistent"])

    def test_many_slanted_edges_and_mixed_flashes(self):
        board = candidate("Bottom", 90)
        pad = board["pads"][0]
        for count in (121, 122):
            points = [[1200+12*i, 2000+7*(i % 2)] for i in range(count-2)]
            right = points[-1][0]
            points += [[right, 3200], [1200, 3200], [1200, 2000]]
            pad.update(at=[1350, 2520], polygon=points[::-1], size=[right-1200, 1200])
            board["parts"][0]["box"] = [1100, 1800, 3800, 3300]
            board["pads"][1:] = [dict(ref="F8", pin="2", shape="circle", drill=0,
                                      at=[3490, 2700], size=[400, 400], net="port")]
            board["lines"] = [["port", 2, 180, 1350, 2520, 3490, 2520]]
            files = export_cam(board)
            self.assertNotIn("top.gtp", files)
            self.assertIn(b"X1212000Y2007000D01*", files["bottom.gbp"])
            self.assertIn(b"C,0.400*", files["bottom.gbp"])
            self.assertEqual(files["bottom.gbp"].count(b"D01*"), count)
            checks = verify_cam(board, files)["counts"]
            self.assertEqual(checks["bottom.gbs"], count+2)
            self.assertEqual(checks["bottom.gbl"], 3)
            self.assertTrue(inspect_assembly(board, files)["consistent"])
            node, = ElementTree.fromstring(svg(board)).findall(".//{*}polygon")
            self.assertEqual(len(node.get("points").split()), count+1)
            files["bottom.gbp"] = files["bottom.gbp"].replace(b"X1212000", b"X1213000")
            with self.assertRaisesRegex(ValueError, "填充区第") as raised:
                verify_cam(board, files)
            self.assertLess(len(str(raised.exception)), 150)

    def test_reject_bad_regions_and_strokes(self):
        board = candidate()
        files = export_cam(board)
        for name, old, new in (
            ("top.gtl", REGION, b""),
            ("top.gtl", b"G36*", b"G36*\nG36*"),
            ("top.gtl", b"G37*", b""),
            ("top.gtl", b"X2800000Y3007000D01*\n", b""),
            ("top.gtl", b"X2400000Y2600000D01*", b"X2401000Y2600000D01*"),
            ("top.gtp", b"X2800000", b"X2801000"),
            ("top.gtp", b"G37*", b"G37*\nG37*"),
            ("top.gts", b"0.086", b"0.085"),
            ("top.gts", b"G36*", b"G36*\nD10*"),
            ("top.gts", b"X3500000Y2600000D01*", b"X3500000Y2600000D03*"),
            ("top.gts", b"Y3501000D02*\nX2400000Y2600000D01*", b"Y3501000D02*\nX2400000Y2601000D01*"),
        ):
            with self.subTest(name=name, old=old):
                self.assertIn(old, files[name])
                with self.assertRaisesRegex(ValueError, name):
                    verify_cam(board, {**files, name: files[name].replace(old, new, 1)})

    def test_reject_inconsistent_pad_data(self):
        files = export_cam(candidate())
        path = candidate()["pads"][0]["polygon"]
        for key, change in (("polygon", path[:-1]), ("polygon", [*path[:3], path[1], *path[3:]]),
                            ("polygon", [path[0], path[2], path[1], *path[3:]]),
                            ("at", [2400, 2600]), ("at", [3100, 3150]), ("shape", "rect"),
                            ("size", [1100, 902]), ("drill", 50)):
            board = candidate()
            board["pads"][0][key] = change
            for check in (export_cam, svg, lambda b: inspect_assembly(b, files)):
                with self.subTest(key=key, value=change), self.assertRaises(ValueError):
                    check(board)

    def test_renamed_and_isolated(self):
        board = candidate("Bottom", 270, 59, origin=(3250, 3210))
        board["parts"][0]["ref"] = board["pads"][0]["ref"] = "Z109"
        board["pads"][0]["net"] = "sense"
        expected = verify_cam(board, export_cam(board))
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp, "copperpact")
            package.mkdir()
            for name in ("__init__.py", "board_cam.py", "board_view.py", "board_assembly.py",
                         "contract.py", "pad_polygon.py"):
                shutil.copyfile(Path(board_cam.__file__).parent / name, package / name)
            program = ("import json,sys; from copperpact.board_cam import export_cam,verify_cam; "
                       "from copperpact.board_view import svg; "
                       "from copperpact.board_assembly import inspect_assembly; "
                       "b=json.load(sys.stdin); c=export_cam(b); assert '<polygon ' in svg(b); "
                       "assert inspect_assembly(b,c)['consistent']; print(json.dumps(verify_cam(b,c)))")
            run = subprocess.run([sys.executable, "-B", "-X", "utf8", "-E", "-S", "-c", program],
                                 cwd=tmp, encoding="utf8", input=json.dumps(board),
                                 capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), expected)
