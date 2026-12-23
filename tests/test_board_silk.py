"""Manually dimensioned Gerber artwork, independent of board generation."""

from copy import deepcopy
from io import BytesIO
import json
from math import hypot
import unittest
from zipfile import ZipFile

from copperpact.board_silk import inspect_silk


def layer(name, aperture, artwork):
    return (f"G04 Layer: {name}*\n%FSLAX45Y45*%\n%MOMM*%\n{aperture}\n"
            f"G75*\nG54D10*\n{artwork}\nM02*\n").encode("ascii")


def packed(layers):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for ext, data in layers.items():
            z.writestr("job."+ext, data)
    return out.getvalue()


def fixture(top="G01X50000Y50000D02*\nG01X150000Y50000D01*", bottom=""):
    board = dict(unit="um", board=[0, 0, 2000, 2000], rules={"mask": 75},
                 pads=[dict(ref="K8", pin="A3", at=[1000, 1000], drill=150, size=[300, 300])])
    mask = "%ADD10C,0.4*%", "G01X100000Y100000D03*"
    pen = "%ADD10C,0.1*%\n%ADD11C,0.02*%"
    outline = ("G01X0Y0D02*\nG01X200000Y0D01*\nG01X200000Y200000D01*\n"
               "G01X0Y200000D01*\nG01X0Y0D01*")
    return board, dict(GTO=layer("TopSilkscreenLayer", pen, top),
                       GBO=layer("BottomSilkscreenLayer", pen, bottom),
                       GTS=layer("TopSolderMaskLayer", *mask), GBS=layer("BottomSolderMaskLayer", *mask),
                       GKO=layer("BoardOutlineLayer", "%ADD10C,0.05*%", outline))


class Silk(unittest.TestCase):
    def test_coincident_draw_is_painted_ink_not_a_flash_or_a_skipped_vertex(self):
        point = "G01X50000Y100000D02*\nG01X50000Y100000D01*"
        board, layers = fixture(point)
        data = inspect_silk(board, packed(layers))["layers"]["GTO"]
        self.assertEqual((data["strokes"], data["flashes"], data["duplicate_vertices"]), (1, 0, 0))
        self.assertEqual((data["min_width_um"], data["min_mask_gap_um"], data["min_edge_gap_um"]),
                         (100, 250, 450))
        _, layers = fixture(bottom="G54D11*\n"+point.replace("X50000", "X80000"))
        result = inspect_silk(board, packed(layers))
        self.assertTrue(result["complete"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual((result["min_width_um"], result["min_mask_gap_um"]), (20, -10))
        self.assertEqual(result["layers"]["GBO"]["nearest_mask"]["silk_line"], 10)
        layers["GBO"] = layer("BottomSilkscreenLayer", "%ADD10R,0.1X0.1*%", point)
        self.check_invalid(board, packed(layers))
        _, layers = fixture(point)
        layers["GKO"] = layers["GKO"].replace(b"X0Y0D02*", b"X0Y0D02*\nG01X0Y0D01*")
        self.check_invalid(board, packed(layers))

    def test_same_point_between_arcs_has_its_own_stroke(self):
        board, layers = fixture("G01X50000Y85000D02*\nG03X50000Y115000I0J15000D01*\n"
                                "G01X50000Y115000D01*\nG03X50000Y85000I0J-15000D01*")
        top = inspect_silk(board, packed(layers))["layers"]["GTO"]
        self.assertEqual((top["arcs"], top["strokes"], top["flashes"]), (2, 3, 0))
        self.assertAlmostEqual(top["min_mask_gap_um"], 100, delta=.02)

    def test_actual_windows_only_used_width_and_present_blank_face(self):
        board, layers = fixture()
        original = deepcopy(board)
        report = inspect_silk(board, packed(layers))
        self.assertEqual(board, original)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertTrue(report["complete"])
        self.assertEqual(report["status"], "review_required")
        self.assertFalse(report["release_allowed"])
        self.assertEqual(report["unit"], "um")
        self.assertEqual(report["min_mask_gap_um"], 250)
        self.assertEqual(report["min_edge_gap_um"], 450)
        self.assertEqual(report["min_width_um"], 100)
        self.assertIsNone(report["layers"]["GBO"]["min_width_um"])
        self.assertIsNone(report["layers"]["GBO"]["min_mask_gap_um"])
        self.assertEqual(report["layers"]["GBO"]["mask_openings"], 1)

    def test_rename_move_resize_and_measure_other_face(self):
        board, layers = fixture(bottom="G01X140000Y10000D02*\nG01X140000Y180000D01*")
        board["pads"][0].update(ref="P92", pin="X")
        layers["GBS"] = layers["GBS"].replace(b"0.4", b"0.52").replace(b"X100000", b"X100014")
        layers["GBO"] = layers["GBO"].replace(b"0.1*", b"0.08*")
        report = inspect_silk(board, packed(layers))
        self.assertEqual(report["min_width_um"], 80)
        self.assertEqual(report["min_mask_gap_um"], 99.86)
        self.assertEqual(report["min_edge_gap_um"], 60)
        self.assertEqual(report["layers"]["GTO"]["min_mask_gap_um"], 250)
        nearby = report["layers"]["GBO"]["nearest_mask"]
        self.assertEqual((nearby["ref"], nearby["pin"]), ("P92", "X"))

    def test_rectangle_crossing_and_rounded_corner(self):
        board, layers = fixture("G01X50000Y100000D02*\nG01X150000Y100000D01*")
        board["pads"][0]["shape"] = "rect"
        for ext in ("GTS", "GBS"):
            layers[ext] = layers[ext].replace(b"10C,0.4", b"10R,0.4X0.4")
        report = inspect_silk(board, packed(layers))
        self.assertEqual(report["status"], "blocked")
        self.assertLess(report["min_mask_gap_um"], 0)
        # Independent aperture description: a 300 um square core, radius 50 um.
        macro = ("%AMRoundRect*1,1,$1,$2,$3*1,1,$1,$4,$5*1,1,$1,0-$2,0-$3*1,1,$1,0-$4,0-$5*"
                 "20,1,$1,$2,$3,$4,$5,0*20,1,$1,$4,$5,0-$2,0-$3,0*"
                 "20,1,$1,0-$2,0-$3,0-$4,0-$5,0*20,1,$1,0-$4,0-$5,$2,$3,0*"
                 "4,1,4,$2,$3,$4,$5,0-$2,0-$3,0-$4,0-$5,$2,$3,0*%\n"
                 "%ADD10RoundRect,0.1X-0.15X0.15X0.15X0.15*%")
        layers["GTS"] = layer("TopSolderMaskLayer", macro, "G01X100000Y100000D03*")
        layers["GTO"] = layer("TopSilkscreenLayer", "%ADD10C,0.1*%", "G01X70000Y70000D03*")
        report = inspect_silk(board, packed(layers))
        self.assertEqual(report["layers"]["GTO"]["flashes"], 1)
        self.assertIsNone(report["min_width_um"])
        self.assertAlmostEqual(report["min_mask_gap_um"], hypot(150, 150)-100, delta=.001)

    def test_arc_interior_and_direction(self):
        for mode, metric in (("2", "min_mask_gap_um"), ("3", "min_edge_gap_um")):
            with self.subTest(mode=mode):
                board, layers = fixture("G01X50000Y50000D02*\n"
                                        f"G0{mode}X150000Y50000I50000J0D01*")
                report = inspect_silk(board, packed(layers))
                self.assertTrue(report["complete"])
                self.assertEqual(report["status"], "blocked")
                self.assertLess(report[metric], 0)
                self.assertEqual(report["layers"]["GTO"]["arcs"], 1)
                self.assertLessEqual(report["layers"]["GTO"]["arc_guard_um"], .01)

    def test_fill_enclosure_and_duplicate_boundary_vertex(self):
        board, layers = fixture("G36*\nG01X55000Y100000D02*\nG02X145000Y100000I45000J0D01*\n"
                                "G01X145000Y100000D01*\nG02X55000Y100000I-45000J0D01*\nG37*")
        report = inspect_silk(board, packed(layers))
        data = report["layers"]["GTO"]
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(report["complete"])
        self.assertEqual((data["regions"], data["arcs"], data["duplicate_vertices"]), (1, 2, 1))
        self.assertTrue(data["nearest_mask"]["enclosed"])
        self.assertIsNone(report["min_width_um"])
        self.assertAlmostEqual(report["min_edge_gap_um"], 550, delta=.012)

    def test_reject_uncovered_modes_bad_curves_and_invalid_regions(self):
        start = "G36*\nG01X100Y100D02*\nG01X200Y200D01*\nG01X200Y100D01*\n"
        for art in ("", "G74*", "%LPC*%", "G01X0Y0D01*", "G01X0Y0D02*",
                    "G01X0Y0D02*\nG02X50000Y0I20000J0D01*",
                    "G01X0Y0D02*\nG03X50000Y0D01*",
                    start, start+"G37*", start+"G01X100Y200D01*\nG01X100Y100D01*\nG37*"):
            board, layers = fixture(art)
            with self.subTest(art=art):
                self.check_invalid(board, packed(layers))

    def check_invalid(self, board, raw):
        report = inspect_silk(board, raw)
        self.assertFalse(report["complete"])
        self.assertFalse(report["release_allowed"])
        self.assertEqual(report["status"], "blocked")
        self.assertTrue(report["issues"])

    def test_corruption_wrong_layers_missing_flash_bad_outline(self):
        board, layers = fixture()
        raw = packed(layers)
        for data in (raw[:-100], raw.replace(b"X50000", b"X50001", 1), b"",
                     packed({**layers, "another.GBO": layers["GBO"]}),
                     packed({**layers, "GBO": layers["GTO"]})):
            self.check_invalid(board, data)
        for ext in layers:
            self.check_invalid(board, packed({k: v for k, v in layers.items() if k != ext}))
        for ext, old, new in (("GKO", b"X200000", b"X200100"), ("GTS", b"X100000", b"X100100"),
                              ("GBS", b"G01X100000Y100000D03*", b""), ("GTO", b"M02*", b""),
                              ("GTO", b"MOMM", b"MOIN"), ("GBO", b"%ADD10C", b"%ADD10Unknown")):
            with self.subTest(ext=ext, old=old):
                self.check_invalid(board, packed({**layers, ext: layers[ext].replace(old, new, 1)}))
