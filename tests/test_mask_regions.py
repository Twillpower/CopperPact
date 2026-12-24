"""Hand-specified rectangular mask regions, in 0.01 µm Gerber coordinate units."""

from decimal import Decimal
import unittest

from copperpact import board_layers, board_silk
from copperpact.board_windows import exact_centres
from tests.test_board_layers import layer, packed


def region(vertices):
    rows = [f"G01X{x}Y{y}D0{2 if i == 0 else 1}*" for i, (x, y) in enumerate(vertices)]
    return "\n".join(["G36*", *rows, "G37*"])


CORNERS = [(134000, 264000), (266000, 264000), (266000, 336000), (134000, 336000)]
RECT = region(CORNERS + CORNERS[:1])
FLASH = "G54D10*\nG01X200000Y300000D03*"


class MaskRegions(unittest.TestCase):
    def test_two_sides_both_windings_and_changed_dimensions(self):
        for ref, margin, size, aperture in (("HDR6", 60, [1200, 600], "1.2X0.6"),
                                           ("P27", 35, [1250, 650], "1.25X0.65")):
            board = dict(unit="um", rules=dict(mask=margin), lines=[], vias=[], pads=[
                dict(ref=ref, pin="B", at=[2000, 3000], size=size, shape="rect", drill=350)])
            targets = [dict(ref=ref, pin="B", faces=["GTS", "GBS"])]
            copper = f"%ADD10R,{aperture}*%"
            rows = dict(GTL=layer("TopLayer", copper, FLASH), GBL=layer("BottomLayer", copper, FLASH))
            for offset in range(4):
                points = CORNERS[offset:] + CORNERS[:offset]
                path = points + points[:1]
                rows.update(GTS=layer("TopSolderMaskLayer", "", region(path)),
                            GBS=layer("BottomSolderMaskLayer", "", region(reversed(path))))
                with self.subTest(ref=ref, offset=offset):
                    result = board_layers.verify_layers(board, packed(rows))
                    self.assertTrue(result["mask_match"])
                    self.assertFalse(result["release_allowed"])
                    exact_centres(board, packed(rows), targets)
            shifted = region([(x+1, y) for x, y in path])
            bottom = layer("BottomSolderMaskLayer", "", shifted)
            with self.assertRaises(ValueError):
                exact_centres(board, packed(dict(rows, GBS=bottom)), targets)

    def test_actual_window_corner_and_submicrometre_clearance(self):
        mask = layer("TopSolderMaskLayer", "%ADD10C,0.88*%",
                     RECT+"\nG54D10*\nG01X450000Y300000D03*")
        flashes, tracks = board_layers._parse(mask, "GTS", precise=True)
        self.assertEqual(flashes, {(2000, 3000): ("rect", 1320, 720, 0),
                                   (4500, 3000): ("circle", 880, 880, 0)})
        self.assertFalse(tracks)
        # Only the right edge moves one tick. Do not inflate a region by the active tool.
        odd = layer("BottomSolderMaskLayer", "%ADD10C,0.22*%",
                    "G54D10*\n"+RECT.replace("X266000", "X266001"))
        positions, _ = board_layers._parse(odd, "GBS", precise=True)
        self.assertEqual(positions, {(Decimal("2000.005"), 3000): ("rect", Decimal("1320.01"), 720, 0)})
        ink = layer("TopSilkscreenLayer", "%ADD10C,0.16*%",
                    "G54D10*\nG01X290000Y354000D02*\nG01X300000Y354000D01*")
        for x, gap in ((134000, 220), (134001, 219.992)):
            coords = [(u+x-134000, v) for u, v in CORNERS + CORNERS[:1]]
            data = layer("TopSolderMaskLayer", "", region(coords))
            parsed, _ = board_layers._parse(data, "GTS", precise=True)
            self.assertIn((Decimal(x)/100 + 660, 3000), parsed)
            drawing = board_silk._parse(data, "GTS")
            board = dict(pads=[dict(ref="X9", pin="A", at=[2000, 3000], shape="rect", drill=0)])
            windows = board_silk._openings(drawing, board, False)
            measured = board_silk._measure(board_silk._parse(ink, "GTO"), windows, 6000, 5000)
            # A 240 by 180 µm offset to the sharp corner, less the stroke radius.
            self.assertEqual(measured["min_mask_gap_um"], gap)
            self.assertEqual(measured["nearest_mask"]["mask_line"], 6)

    def test_reject_invalid_boundaries_and_extra_openings(self):
        a, b, c, d = CORNERS
        for ops in (region([a, c, b, d, a]), region([a, b, b, d, a]), region([a, b, c, d]),
                    region([a, b, c, d, (134000, 264001)]), region([a, b, c, d, a, a]),
                    RECT.replace("D01", "D02", 1), RECT.replace("D02", "D03", 1),
                    RECT.replace("G01", "G02", 1), RECT.replace("G37*", ""),
                    RECT.replace("D02*", "D02*\nG54D10*"), "%LPC*%\n"+RECT,
                    RECT.replace("G36*", "G36*\nG36*"), RECT+"\n"+RECT,
                    RECT+"\n"+FLASH, FLASH+"\n"+RECT):
            raw = layer("TopSolderMaskLayer", "%ADD10R,1.32X0.72*%", ops)
            with self.subTest(ops=ops), self.assertRaises(ValueError):
                board_layers._parse(raw, "GTS", precise=True)
            with self.subTest(silk=ops), self.assertRaises(ValueError):
                parsed = board_silk._parse(raw, "GTS")
                board_silk._openings(parsed, dict(pads=[
                    dict(ref="H8", pin="C", at=[2000, 3000], shape="rect", drill=0)]), False)

    def test_regions_stay_out_of_copper_paste_and_outline(self):
        for ext, name in (("GTL", "TopLayer"), ("GBL", "BottomLayer"), ("GTP", "TopPasteMaskLayer")):
            with self.subTest(ext=ext), self.assertRaises(ValueError):
                board_layers._parse(layer(name, "", RECT), ext, precise=True)
        with self.assertRaises(ValueError):
            board_silk._parse(layer("BoardOutlineLayer", "", RECT), "GKO")
