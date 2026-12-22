"""Independent metric coordinates and damaged-file controls for CAM review."""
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

from copperpact import board_cam, board_view


class CamReaders(unittest.TestCase):
    def test_decode_external_aperture_numbering_and_precision(self):
        data = (b"%FSLAX46Y46*%\n%MOMM*%\n%TF.FileFunction,Copper,L1,Top*%\n"
                b"%TF.FilePolarity,Positive*%\n%LPD*%\n%ADD35R,0.901X1.204*%\n"
                b"%ADD55C,0.170*%\n%ADD11O,2.101X0.987*%\nG01*\nD35*\nX2001000Y3502000D03*\n"
                b"D11*\nX3701000Y5902000D03*\n"
                b"D55*\nX2001000Y3502000D02*\nX12001000Y3502000D01*\nM02*\n")
        self.assertEqual(board_cam._read_gerber(data, "Copper,L1,Top"), {
            ("R", (901, 1204), 2001, 3502): 1,
            ("O", (2101, 987), 3701, 5902): 1,
            ("C", (170,), 2001, 3502, 12001, 3502): 1,
        })
        for token in (b"MOMM", b"LPD", b"X46", b"2001000", b"D35*", b"D02*", b"M02*"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                board_cam._read_gerber(data.replace(token, token + b"1"), "Copper,L1,Top")
        with self.assertRaisesRegex(ValueError, "光圈尺寸"):
            board_cam._read_gerber(data.replace(b"2.101", b"0.987"), "Copper,L1,Top")

    def test_plated_holes_share_diameter_tools(self):
        holes = [(1234, 4890, 300), (5051, 3100, 710), (9800, 6700, 300)]
        data = board_cam._drill(holes)
        self.assertIn(b"T01C0.300\nT02C0.710", data)
        self.assertIn(b"X1.234Y4.890\nX9.800Y6.700", data)
        self.assertEqual(board_cam._read_drill(data), dict.fromkeys(holes, 1))
        for token in (b"PLATED", b"METRIC", b"G90", b"T01C", b"T02\n", b"M30"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                board_cam._read_drill(data.replace(token, b"X"))


def sample():
    return dict(unit="um", board=[0, 0, 15000, 9000], rules=dict(mask=41),
                parts=[dict(ref="A3", mpn="接点,左", code="125", footprint="B", at=[3000, 6000],
                            rotation=0, assembly="smd", box=[2200, 5000, 3800, 7000]),
                       dict(ref="J7", mpn="test", code="77", footprint="H", at=[11000, 6000],
                            rotation=0, assembly="pth", package="Twin", manufacturer="Device Lab",
                            box=[10100, 4000, 11900, 8000])],
                pads=[dict(ref="A3", pin="3", net="left", at=[3000, 6000], size=[901, 600], drill=0),
                      dict(ref="J7", pin="a", net="left", at=[11000, 5000], size=[1201, 1201], drill=650),
                      dict(ref="J7", pin="b", net=None, at=[11000, 7000], size=[1400, 1300],
                           drill=650, shape="rect")],
                lines=[["left", 1, 227, 3000, 6000, 5000, 6000],
                       ["left", 2, 215, 5000, 6000, 6000, 5000],
                       ["left", 1, 227, 6000, 5000, 11000, 5000]],
                vias=[["left", 5000, 6000, 600, 310], ["left", 6000, 5000, 600, 310]])


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.board = sample()
        self.files = board_cam.export_cam(self.board)

    def test_metric_copper_mask_drill_and_assembly(self):
        files = self.files
        self.assertEqual(set(files), {"top.gtl", "top.gts", "top.gtp", "bottom.gbl", "bottom.gbs",
                                      "outline.gko", "plated.drl", "cpl.csv", "bom.csv"})
        self.assertIn(b"R,0.901X0.600*", files["top.gtp"])
        self.assertIn(b"R,0.983X0.682*", files["top.gts"])
        for side in ("top.gtl", "bottom.gbl"):
            self.assertIn(b"R,1.400X1.300*", files[side])
            self.assertIn(b"C,1.201*", files[side])
            self.assertIn(b"C,0.600*", files[side])
            self.assertIn(b"X5000000Y6000000D03*", files[side])
        self.assertIn(b"X6000000Y5000000D01*", files["bottom.gbl"])
        self.assertIn(b"R,1.482X1.382*", files["bottom.gbs"])
        self.assertIn(b"C,1.283*", files["bottom.gbs"])
        self.assertIn(b"X15000000Y9000000D01*", files["outline.gko"])
        self.assertIn('A3,125,B,"接点,左",1,smd,,\r\n', files["bom.csv"].decode("utf-8-sig"))
        self.assertIn(b"J7,77,H,test,1,pth,Twin,Device Lab", files["bom.csv"])
        self.assertIn(b"A3,3.000,6.000,Top,0", files["cpl.csv"])
        self.assertNotIn(b"J7", files["cpl.csv"])
        with patch.object(board_cam, "export_cam", side_effect=AssertionError("cannot re-export")):
            report = board_cam.verify_cam(self.board, files)
        self.assertEqual(report["counts"], {"top.gtl": 7, "bottom.gbl": 5, "top.gts": 3,
                                          "bottom.gbs": 2, "top.gtp": 1, "outline.gko": 4,
                                          "plated.drl": 4, "bom.csv": 2, "cpl.csv": 1})
        self.assertTrue(report["consistent"])
        self.assertFalse(report["release_allowed"])
        self.assertEqual(self.board, sample())

    def test_no_stale_drill_or_paste(self):
        for i in (0, 1):
            part = self.board["parts"][i]
            subset = dict(self.board, parts=[part], lines=[], vias=[],
                          pads=[p for p in self.board["pads"] if p["ref"] == part["ref"]])
            files = board_cam.export_cam(subset)
            self.assertEqual("plated.drl" in files, i == 1)
            self.assertEqual("top.gtp" in files, i == 0)
            self.assertEqual(board_cam.verify_cam(subset, files)["placements"], 1-i)
            stale = "plated.drl" if not i else "top.gtp"
            with self.assertRaisesRegex(ValueError, stale):
                board_cam.verify_cam(subset, {**files, stale: self.files[stale]})

    def test_bottom_only_in_top_view(self):
        part = dict(self.board["parts"][0], side="Bottom", rotation=270)
        pad = dict(self.board["pads"][0], at=[3107, 5873], shape="oval", size=[503, 931])
        board = dict(self.board, parts=[part], pads=[pad], lines=[], vias=[])
        files = board_cam.export_cam(board)
        self.assertNotIn("top.gtp", files)
        self.assertNotIn("plated.drl", files)
        self.assertIn(b"%TF.FileFunction,Paste,Bot*%", files["bottom.gbp"])
        self.assertIn(b"A3,3.000,6.000,Bottom,270", files["cpl.csv"])
        self.assertIn(b"O,0.585X1.013*", files["bottom.gbs"])
        for name in ("bottom.gbl", "bottom.gbp"):
            self.assertIn(b"O,0.503X0.931*", files[name])
            self.assertIn(b"X3107000Y5873000D03*", files[name])
        counts = board_cam.verify_cam(board, files)["counts"]
        self.assertEqual((counts["top.gtl"], counts["top.gts"], counts["bottom.gbp"]), (0, 0, 1))
        for name, old, new in (
            ("bottom.gbl", b"O,0.503X0.931", b"R,0.503X0.931"),
            ("bottom.gbp", b"O,0.503X0.931", b"O,0.931X0.503"),
            ("bottom.gbp", b"Paste,Bot", b"Paste,Top"),
            ("bottom.gbs", b"X3107000", b"X11893000"),
            ("cpl.csv", b"Bottom", b"Top"), ("cpl.csv", b"270", b"90"),
        ):
            self.assertIn(old, files[name])
            with self.subTest(name=name, old=old), self.assertRaisesRegex(ValueError, name):
                board_cam.verify_cam(board, {**files, name: files[name].replace(old, new)})
        with self.assertRaisesRegex(ValueError, "top.gtp"):
            board_cam.verify_cam(board, {**files, "top.gtp": self.files["top.gtp"]})
        del files["bottom.gbp"]
        with self.assertRaisesRegex(ValueError, "bottom.gbp"):
            board_cam.verify_cam(board, files)

    def test_both_faces_and_plated_obround(self):
        self.board["parts"][0].update(side="Top", rotation=90)
        self.board["parts"][1].update(rotation=270)
        self.board["parts"].append(dict(self.board["parts"][0], ref="N5", side="Bottom",
                                        at=[7150, 3000], box=[6000, 2000, 8300, 4000], rotation=180))
        self.board["pads"][0].update(shape="circle", size=[711, 711])
        self.board["pads"][1].update(shape="oval", size=[1431, 1013])
        self.board["pads"].append(dict(ref="N5", pin="1", net=None, at=[7147, 3009],
                                       size=[825, 431], drill=0, shape="rect"))
        files = board_cam.export_cam(self.board)
        self.assertIn(b"A3,3.000,6.000,Top,90", files["cpl.csv"])
        self.assertIn(b"N5,7.150,3.000,Bottom,180", files["cpl.csv"])
        self.assertNotIn(b"J7", files["cpl.csv"])
        for top, bottom in (("top.gtl", "bottom.gbl"), ("top.gtp", "bottom.gbp")):
            self.assertIn(b"C,0.711*", files[top])
            self.assertNotIn(b"R,0.825X0.431*", files[top])
            self.assertIn(b"R,0.825X0.431*", files[bottom])
            self.assertNotIn(b"C,0.711*", files[bottom])
        self.assertIn(b"C,0.793*", files["top.gts"])
        self.assertIn(b"R,0.907X0.513*", files["bottom.gbs"])
        for name in ("top.gtl", "bottom.gbl"):
            self.assertIn(b"O,1.431X1.013*", files[name])
        for name in ("top.gts", "bottom.gbs"):
            self.assertIn(b"O,1.513X1.095*", files[name])
        self.assertEqual(files["plated.drl"], self.files["plated.drl"])
        counts = board_cam.verify_cam(self.board, files)["counts"]
        self.assertEqual((counts["top.gtp"], counts["bottom.gbp"], counts["cpl.csv"]), (1, 1, 2))
        wrong = files["top.gtp"].replace(b"Paste,Top", b"Paste,Bot")
        with self.assertRaisesRegex(ValueError, "bottom.gbp"):
            board_cam.verify_cam(self.board, {**files, "bottom.gbp": wrong})

    def test_defaults_and_unrotated_top_agree_byte_for_byte(self):
        for part in self.board["parts"]:
            part["side"] = "Top"
        self.board["pads"][0]["shape"] = "rect"
        self.board["pads"][1]["shape"] = "circle"
        self.assertEqual(board_cam.export_cam(self.board), self.files)
        self.assertTrue(board_cam.verify_cam(self.board, self.files)["consistent"])

    def test_renaming_and_parameter_sensitivity(self):
        self.board["parts"][0]["ref"] = self.board["pads"][0]["ref"] = "U97"
        renamed = board_cam.export_cam(self.board)
        self.assertEqual([k for k in renamed if renamed[k] != self.files[k]], ["bom.csv", "cpl.csv"])
        self.board["rules"]["mask"] = 0
        self.board["lines"][1][2] = 197
        self.board["vias"][0][-1] = 218
        other = board_cam.export_cam(self.board)
        self.assertEqual({k for k in other if other[k] != renamed[k]},
                         {"top.gts", "bottom.gbs", "bottom.gbl", "plated.drl"})
        self.assertIn(b"R,0.901X0.600*", other["top.gts"])
        self.assertIn(b"C,0.197*", other["bottom.gbl"])
        self.assertIn(b"C0.218", other["plated.drl"])
        board_cam.verify_cam(self.board, other)
        with self.assertRaises(ValueError):
            board_cam.verify_cam(self.board, renamed)

    def test_independent_tamper_controls(self):
        for name, old, new in (
            ("bom.csv", b"J7,77,H,test,1,pth", b"J7,77,H,test,2,pth"),
            ("bom.csv", b"77,H", b"77,B"),
            ("bom.csv", b"Twin", b"Pair"), ("bom.csv", b"Device Lab", b"Unknown"),
            ("cpl.csv", b"Top", b"Bottom"), ("cpl.csv", b"Top,0", b"Top,180"),
            ("cpl.csv", b"A3,3.000,6.000,Top,0\r\n", b""),
            ("cpl.csv", b"3.000", b"3.500"), ("plated.drl", b"X5.000", b"X5.100"),
            ("plated.drl", b"C0.310", b"C0.630"), ("top.gtl", b"0.227", b"0.210"),
            ("top.gtp", b"0.901", b"0.990"), ("bottom.gbl", b"L2,Bot", b"L1,Top"),
            ("top.gts", b"Negative", b"Positive"), ("bottom.gbs", b"1.482", b"1.480"),
            ("outline.gko", b"15000000", b"15080000"),
            ("top.gtl", b"M02*", b"X5000000Y6000000D03*\nM02*"),
        ):
            with self.subTest(name=name, old=old):
                self.assertIn(old, self.files[name])
                files = {**self.files, name: self.files[name].replace(old, new, 1)}
                with self.assertRaisesRegex(ValueError, name):
                    board_cam.verify_cam(self.board, files)
        for name in self.files:
            for files in ({k: v for k, v in self.files.items() if k != name},
                          {**self.files, name: b""}):
                with self.assertRaisesRegex(ValueError, name):
                    board_cam.verify_cam(self.board, files)
        self.assertEqual(self.board, sample())

    def test_reject_inconsistent_inputs(self):
        for key, index, field, value in (
            ("parts", 0, "rotation", 45), ("parts", 0, "mpn", "=6+7"), ("parts", 1, "ref", "A3"),
            ("parts", 0, "rotation", False), ("parts", 0, "side", 2), ("parts", 1, "side", "Bottom"),
            ("parts", 0, "layer", 2),
            ("pads", 0, "side", "Bottom"), ("pads", 1, "shape", "oval"), ("pads", 2, "shape", "ellipse"),
            ("pads", 1, "size", [900, 1100]), ("pads", 2, "drill", 1300),
            ("pads", 0, "shape", "circle"), ("pads", 0, "at", [50, 8999]),
            ("vias", 1, 4, True), ("lines", 1, 1, 3), ("lines", 0, 2, 0),
        ):
            board = deepcopy(self.board)
            board[key][index][field] = value
            with self.subTest(key=key, field=field), self.assertRaises(ValueError):
                board_cam.export_cam(board)
        for board in (dict(self.board, rules={"mask": -1}), dict(self.board, status="rejected"),
                      dict(self.board, vias=self.board["vias"] * 2), dict(self.board, unit="mm")):
            with self.assertRaises(ValueError):
                board_cam.verify_cam(board, self.files)

    def test_minimal_package_without_assets(self):
        self.board["parts"][0].update(side="Bottom", rotation=90)
        self.board["pads"][0]["shape"] = "oval"
        root = Path(board_cam.__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp, "copperpact")
            package.mkdir()
            for name in ("__init__.py", "board_cam.py", "board_view.py", "contract.py"):
                shutil.copyfile(root / name, package / name)
            code = ("import json,sys; from copperpact.board_cam import export_cam,verify_cam; "
                    "from copperpact.board_view import svg; b=json.loads(sys.stdin.read()); "
                    "assert svg(b).startswith('<svg'); f=export_cam(b); "
                    "assert 'bottom.gbp' in f and 'top.gtp' not in f; print(verify_cam(b,f)['holes'])")
            result = subprocess.run([sys.executable, "-B", "-E", "-X", "utf8", "-S", "-c", code],
                                    cwd=tmp, input=json.dumps(self.board), encoding="utf-8",
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "4")


class BoardPreviewTests(unittest.TestCase):
    def test_same_scale_flipped_y_and_distinct_layers(self):
        for height in (9000, 21500):
            board = sample()
            board["board"][3] = height
            doc = ElementTree.fromstring(board_view.svg(board))
            physical = doc.find("{*}g")
            sx, sy = map(float, physical.get("transform").split("scale(")[1].rstrip(")").split())
            self.assertEqual(sx, -sy)
            self.assertAlmostEqual(max(15000*sx/1072, height*sx/1260), 1)
            sides = physical.findall("{*}g[@data-layer]")
            self.assertEqual([g.get("data-layer") for g in sides], ["2", "1"])
            self.assertNotEqual(sides[0].get("stroke"), sides[1].get("stroke"))
            self.assertEqual(sides[0][0].get("d"), "M5000 6000 L6000 5000")
            self.assertEqual(sides[0][0].get("stroke-width"), "215")
            self.assertIsNotNone(physical.find('.//{*}rect[@x="2549.5"][@width="901"]'))
            self.assertIsNotNone(physical.find('.//{*}circle[@cx="5000"][@r="155.0"]'))
            self.assertIsNotNone(physical.find('.//{*}circle[@cx="11000"][@r="600.5"]'))
            texts = {node.text for node in doc.findall("{*}text")}
            self.assertTrue({"A3", "J7", f"{height/1000:g} mm", "底层走线", "顶层走线"} <= texts)

    def test_labels_are_text_only_and_invalid_boxes_stop(self):
        board = sample()
        ref = '</text><script>alert("X")</script>&' * 3
        board["parts"][0]["ref"] = board["pads"][0]["ref"] = ref
        board["pads"][0]["pin"] = '</title><image href="file"/>'
        source = board_view.svg(board)
        self.assertNotIn("<script", source)
        self.assertNotIn("<image", source)
        doc = ElementTree.fromstring(source)
        label, = [node for node in doc.findall("{*}text") if node.text == ref]
        self.assertLess(float(label.get("font-size")), 20)
        board["parts"][0]["box"][2] = 23000
        with self.assertRaises(ValueError):
            board_view.svg(board)
