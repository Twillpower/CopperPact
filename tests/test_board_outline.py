"""Hand-sized metric board perimeter, PTH and via data. No editor required."""

from collections import Counter
from decimal import Decimal
from io import BytesIO
import unittest
from zipfile import ZipFile

from copperpact.board_native import _drills, check_gerber
from copperpact.library import EdaError


HEADER = "%FSLAX45Y45*%\n%MOMM*%\n"
OUTLINE = ("G04 Layer: BoardOutlineLayer*\n" + HEADER +
           "%ADD11C,0.10160*%\n%ADD17C,0.2000*%\nG75*\n\nG04 PolygonModel Start*\n"
           "G54D11*\nG01X0Y0D02*\nG01X0Y800000D01*\nG01X1100000Y800000D01*\n"
           "G01X1100000Y0D01*\nG01X0Y0D01*\n\nM02*\n\n")
MAIN = (";TYPE=PLATED\n;Layer: PTH_Through\nM48\nMETRIC,LZ,0000.00000\n"
        ";Hole size 1 = 0.75002 METRIC\nT01C0.75002\nT02C0.34500\n%\nG05\nG90\n"
        "T01\nX2.75002Y1.25\nT02\nX5.5Y5.0\nM30")
VIA = (";TYPE=PLATED\n;Layer: PTH_Through_Via\nM48\nMETRIC,LZ,0000.00000\n"
       "T01C0.34500\n%\nG05\nG90\nT01\nX5.5Y5.0\nM30")


def board():
    return dict(board=[0, 0, 11000, 8000], pads=[dict(at=[2750, 1250], drill=750)],
                vias=[["test", 5500, 5000, 700, 345]], lines=[])


def bundle(outline=OUTLINE, main=MAIN, via=None, extra=None):
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        for layer in ("GTL", "GBL", "GTS", "GBS"):
            archive.writestr("check."+layer, HEADER+"M02*")
        archive.writestr("edge.GKO", outline)
        if main is not None:
            archive.writestr("Drill_PTH_Through.DRL", main)
        if via is not None:
            archive.writestr("Drill_PTH_Through_Via.DRL", via)
        if extra:
            archive.writestr(extra, MAIN)
    return result.getvalue()


class BoardOutline(unittest.TestCase):
    def test_exact_decimal_and_supplementary_subset(self):
        raw = MAIN.encode()
        self.assertEqual(_drills(raw, precise=True),
                         Counter({(Decimal("2750.02"), 1250, Decimal("750.02")): 1,
                                  (5500, 5000, 345): 1}))
        self.assertEqual(_drills(raw), Counter({(2750, 1250, 750): 1, (5500, 5000, 345): 1}))
        for via in (None, VIA):
            data = bundle(via=via)
            self.assertEqual(check_gerber(data, board()), data)

    def test_other_direction_origin_and_dimensions(self):
        other = board()
        other["board"][2] = 12560
        contour = OUTLINE.split("G54D11*")[0] + (
            "G54D11*\nG01X1256000Y800000D02*\nG01X0Y800000D01*\nG01X0Y0D01*\n"
            "G01X1256000Y0D01*\nG01X1256000Y800000D01*\nM02*")
        data = bundle(outline=contour.replace("\n", "\r\n"))
        self.assertEqual(check_gerber(data, other), data)
        with self.assertRaises(EdaError):
            check_gerber(data, board())

    def test_same_corners_with_crossing_and_extra_operations(self):
        a, b = "G01X0Y800000D01*\n", "G01X1100000Y800000D01*\n"
        for before, after in (
            (a+b, b+a), (a, a.replace("800000", "800001")), ("X0Y0D01*", "X1Y0D01*"),
            ("BoardOutlineLayer", "BottomLayer"), ("G54D11*", "G54D17*"),
            ("G54D11*", "G54D87*"), ("G75*", "%LPC*%\nG75*"),
            ("G75*", "%ADD11C,0.1016*%\nG75*"), ("0.10160", "0.10159"),
            ("G01X0Y0D02*", "G01X0Y0D01*"), (b, b + "G01X350Y500D03*\n"),
            ("M02*", "G02X0Y0I0J150D01*\nM02*"), ("M02*", "M02*\nM02*"),
        ):
            with self.subTest(after=after), self.assertRaises(EdaError):
                check_gerber(bundle(outline=OUTLINE.replace(before, after, 1)), board())

    def test_drill_command_order_and_physical_records(self):
        for before, after in (
            (";TYPE=PLATED", ";TYPE=NON_PLATED"), ("M48", ""), ("G05\nG90", "G90\nG05"),
            ("G05", "G05\nG91"), ("M30", "M30\nG90"), ("METRIC,LZ", "INCH,LZ"),
            ("T01C0.75002", "T01C0.75049"), ("T02C0.34500", "T1C0.34500"),
            ("T02C0.34500", "T02C0.00000"), ("T02\n", "T77\n"), ("G90\nT01", "G90"),
            ("X5.5Y5.0", "X5.5Y5.0\nX5.500Y5.000"), ("X5.5Y5.0", "X5.5Y5.0G85X6.5Y5.0"),
            ("X5.5Y5.0", "X5.5Y5.000001"), ("X5.5Y5.0", "X5.6Y5.0"), ("X5.5Y5.0", ""),
        ):
            with self.subTest(after=after), self.assertRaises(EdaError):
                check_gerber(bundle(main=MAIN.replace(before, after, 1)), board())
        for raw in (b"", b"\xff", b";TYPE=PLATED\nM30", b";TYPE=PLATED\nM48\nMETRIC,LZ,0000.00000\nM30"):
            with self.subTest(raw=raw), self.assertRaises(EdaError):
                _drills(raw)

    def test_mismatched_supplement_extra_or_missing_table(self):
        for changes in (
            dict(via=VIA.replace("0.34500", "0.34501")), dict(via=VIA.replace("5.5Y", "5.50001Y")),
            dict(via=VIA.replace("_Via", "")), dict(via=MAIN), dict(via=VIA, main=None),
            dict(extra="Drill_NPTH_Through.DRL"), dict(extra="more.DRL"), dict(extra="next.GKO"),
        ):
            with self.subTest(keys=list(changes)), self.assertRaises(EdaError):
                check_gerber(bundle(**changes), board())
