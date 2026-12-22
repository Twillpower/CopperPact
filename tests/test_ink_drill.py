"""Hand-dimensioned drills and metric 4.5 positive artwork, independent of CAM output."""

from copy import deepcopy
from io import BytesIO
import unittest
from zipfile import ZipFile

from copperpact.ink_drill import check


TRACE = "G01X50000Y75000D02*\nG01X150000Y75000D01*"
MAIN = (";TYPE=PLATED\n;Layer: PTH_Through\nM48\nMETRIC,LZ,0000.00000\n"
        "T01C0.30000\n%\nG05\nG90\nT01\nX1.0Y1.0\nM30")


def layer(name, width, operations):
    return (f"G04 Layer: {name}*\n%FSLAX45Y45*%\n%MOMM*%\n%ADD10C,{width}*%\n"
            f"G75*\nG54D10*\n{operations}\nM02*")


def fixture(top=TRACE):
    board = dict(unit="um", board=[0, 0, 2000, 2000], pads=[], lines=[],
                 vias=[["return", 1000, 1000, 600, 300]])
    edge = ("G01X0Y0D02*\nG01X200000Y0D01*\nG01X200000Y200000D01*\n"
            "G01X0Y200000D01*\nG01X0Y0D01*")
    dot = "G01X100000Y100000D03*"
    return board, {"edge.GKO": layer("BoardOutlineLayer", "0.1016", edge),
                   "face.GTO": layer("TopSilkscreenLayer", "0.1", top),
                   "face.GBO": layer("BottomSilkscreenLayer", "0.1", dot),
                   "face.GTL": layer("TopLayer", "0.6", dot),
                   "face.GBL": layer("BottomLayer", "0.6", dot),
                   "face.GTS": layer("TopSolderMaskLayer", "0.1", ""),
                   "face.GBS": layer("BottomSolderMaskLayer", "0.1", ""),
                   "Drill_PTH_Through.DRL": MAIN}


def packed(layers):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for name, data in layers.items():
            z.writestr(name, data)
    return out.getvalue()


class InkDrill(unittest.TestCase):
    def test_ring_overlap_is_advisory_and_bottom_ink_is_out_of_scope(self):
        board, layers = fixture()
        saved = deepcopy(board)
        result = check(packed(layers), board)
        self.assertEqual(result["min_via_um"], 50)
        self.assertEqual(result["min_copper_um"], -100)
        self.assertTrue(result["copper_overlap"])
        self.assertEqual(result["nearest_via"]["silk_line"], 8)
        self.assertEqual(result["nearest_copper"]["net"], "return")
        self.assertFalse(result["release_allowed"])
        self.assertEqual(board, saved)

    def test_drill_and_copper_use_separate_unrounded_measurements(self):
        board, layers = fixture()
        layers["Drill_PTH_Through.DRL"] = MAIN.replace("Y1.0", "Y1.00021").replace("0.30000", "0.29990")
        layers["face.GTL"] = layers["face.GTL"].replace("Y100000", "Y99979").replace("0.6*", "0.6001*")
        result = check(packed(layers), board)
        self.assertEqual(result["min_via_um"], 50.26)
        self.assertEqual(result["min_copper_um"], -100.26)
        layers["face.GTO"] = layers["face.GTO"].replace("Y75000", "Y79995")
        layers["Drill_PTH_Through.DRL"] = MAIN.replace("Y1.0", "Y0.99993")
        with self.assertRaisesRegex(ValueError, "钻边"):
            check(packed(layers), board)

    def test_other_net_other_hole_and_nearest_feature(self):
        board, layers = fixture(TRACE+"\nG01X158000Y140000D03*")
        board["vias"].append(["sense", 1400, 1400, 340, 200])
        layers["Drill_PTH_Through.DRL"] = MAIN.replace("%", "T02C0.2\n%").replace(
            "M30", "T02\nX1.4Y1.4\nM30")
        for key in ("face.GTL", "face.GBL"):
            layers[key] = layers[key].replace("G75*", "%ADD11C,0.34*%\nG75*").replace(
                "M02*", "G54D11*\nG01X140000Y140000D03*\nM02*")
        result = check(packed(layers), board)
        self.assertEqual(result["min_via_um"], 30)
        self.assertEqual(result["nearest_via"]["net"], "sense")
        self.assertEqual(result["nearest_copper"]["net"], "return")

    def test_tangent_crossing_flash_arc_and_enclosing_fill(self):
        contour = ("G36*\nG01X50000Y50000D02*\nG01X150000Y50000D01*\n"
                   "G01X150000Y150000D01*\nG01X50000Y150000D01*\nG01X50000Y50000D01*\nG37*")
        for art in (TRACE.replace("75000", "80000"), TRACE.replace("75000", "100000"),
                    "G01X119999Y100000D03*", "G01X50000Y50000D02*\n"
                    "G02X150000Y50000I50000J0D01*", contour):
            board, layers = fixture(art)
            with self.subTest(art=art), self.assertRaisesRegex(ValueError, "钻边"):
                check(packed(layers), board)

    def test_zero_vias_and_present_blank_top(self):
        board, layers = fixture("")
        self.assertIsNone(check(packed(layers), board)["min_via_um"])
        board, layers = fixture()
        board["vias"].clear()
        del layers["Drill_PTH_Through.DRL"]
        for key in ("face.GTL", "face.GBL"):
            layers[key] = layers[key].replace("G01X100000Y100000D03*", "")
        result = check(packed(layers), board)
        self.assertIsNone(result["min_via_um"])
        self.assertIsNone(result["min_copper_um"])
        self.assertFalse(result["copper_overlap"])

    def test_through_pad_not_counted_as_via(self):
        board, layers = fixture()
        board["pads"].append(dict(at=[600, 750], drill=300))
        layers["Drill_PTH_Through.DRL"] = MAIN.replace("M30", "X0.6Y0.75\nM30")
        for key in ("face.GTL", "face.GBL"):
            layers[key] = layers[key].replace("M02*", "G01X60000Y75000D03*\nM02*")
        for key in ("face.GTS", "face.GBS"):
            layers[key] = layers[key].replace("0.1*", "0.7*").replace("M02*", "G01X60000Y75000D03*\nM02*")
        self.assertEqual(check(packed(layers), board)["min_via_um"], 50)

    def test_refuse_missing_corrupt_or_inconsistent_data(self):
        board, layers = fixture()
        bad_copy = MAIN.replace("PTH_Through", "PTH_Through_Via").replace("X1.0", "X1.00001")
        for bad in (b"", packed(layers)[:-100], packed({**layers, "more.GTO": layers["face.GTO"]}),
                    packed({**layers, "Drill_PTH_Through_Via.DRL": bad_copy}),
                    packed({**layers, "face.GTL": layers["face.GTL"].replace("0.6*", "0.5*")}),
                    packed({**layers, "face.GTL": layers["face.GTL"].replace("C,0.6", "R,0.6X0.6")}),
                    packed({**layers, "face.GTO": layers["face.GTO"].replace("G75*", "%LPC*%")}),
                    *(packed({k: v for k, v in layers.items() if k != key})
                      for key in ("face.GTO", "face.GTL", "Drill_PTH_Through.DRL"))):
            with self.assertRaises(ValueError):
                check(bad, board)
        for via in (["bad", 1000, 1000, 300, 300], ["bad", 1000, 1000, 600, 301],
                    ["bad", 1000, 1000, 600, True], ["bad", 1000, 1000, 600]):
            with self.subTest(via=via), self.assertRaises(ValueError):
                check(packed(layers), dict(board, vias=[via]))
