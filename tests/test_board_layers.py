"""Independent 4.5 Gerber records. Includes a bottom track and a via."""

from copy import deepcopy
from io import BytesIO
import unittest
from zipfile import ZipFile

from copperpact.board_layers import verify_layers


ROUND_RECT = (b"%AMRoundRect*1,1,$1,$2,$3*1,1,$1,$4,$5*1,1,$1,0-$2,0-$3*1,1,$1,0-$4,0-$5*"
              b"20,1,$1,$2,$3,$4,$5,0*20,1,$1,$4,$5,0-$2,0-$3,0*"
              b"20,1,$1,0-$2,0-$3,0-$4,0-$5,0*20,1,$1,0-$4,0-$5,$2,$3,0*"
              b"4,1,4,$2,$3,$4,$5,0-$2,0-$3,0-$4,0-$5,$2,$3,0*%\n")


def rounded(params, macro=ROUND_RECT):
    return macro + b"%ADD10RoundRect," + params + b"*%"


def layer(name, apertures, ops):
    return (f"G04 Layer: {name}*\n%FSLAX45Y45*%\n%MOMM*%\n{apertures}\n"
            f"G75*\n{ops}\nM02*\n").encode("ascii")


def records():
    board = dict(unit="um", rules={"mask": 30}, pads=[
        dict(ref="Q4", pin="5", drill=0, size=[500, 800], at=[1200, 1300]),
        dict(ref="P3", pin="1", drill=600, size=[1000, 1000], at=[4100, 1300])],
        lines=[["trace", 1, 230, 1200, 1300, 2000, 1300],
               ["trace", 2, 200, 4100, 1300, 2000, 1300]],
        vias=[["trace", 2000, 1300, 700, 300]])
    top = "G54D10*\nG01X120000Y130000D03*"
    hole = "G54D11*\nG01X410000Y130000D03*"
    via = "G54D12*\nG01X200000Y130000D03*"
    lower = "%ADD11C,1.0*%\n%ADD12C,0.7*%"
    both = f"{hole}\n{via}\nG54D13*\nG01X200000Y130000D02*"
    rows = dict(
        GTL=layer("TopLayer", f"%ADD10R,0.5X0.8*%\n{lower}\n%ADD13C,0.23*%",
                  f"{top}\n{both}\nG01X120000Y130000D01*"),
        GBL=layer("BottomLayer", lower+"\n%ADD13C,0.2*%", both+"\nG01X410000Y130000D01*"),
        GTP=layer("TopPasteMaskLayer", "%ADD10R,0.5X0.8*%", top),
        GTS=layer("TopSolderMaskLayer", "%ADD10R,0.56X0.86*%\n%ADD11C,1.06*%", top+"\n"+hole),
        GBS=layer("BottomSolderMaskLayer", "%ADD11C,1.06*%", hole))
    return board, rows


def packed(layers):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for ext, data in layers.items():
            z.writestr("plane."+ext, data)
    return out.getvalue()


class BoardLayers(unittest.TestCase):
    def test_round_mask_all_starting_corners_both_directions(self):
        board, rows = records()
        board["pads"][0].update(ref="R8", pin="2")
        corners = (b"-0.25X-0.4", b"-0.25X0.4", b"0.25X0.4", b"0.25X-0.4")
        for i, a in enumerate(corners):
            for b in (corners[i-1], corners[(i+1) % 4]):
                tool = rounded(b"0.0616X" + a + b"X" + b)
                layer_data = rows["GTS"].replace(b"%ADD10R,0.56X0.86*%", tool)
                with self.subTest(a=a, b=b):
                    result = verify_layers(board, packed(dict(rows, GTS=layer_data)))
                    self.assertFalse(result["mask_match"])
                    self.assertEqual(result["mask_differences"], [
                        dict(layer="GTS", ref="R8", pin="2", at_um=[1200, 1300], expected_um=30,
                             expansion_um=[30.8, 30.8], delta_um=[.8, .8], radius_um=30.8)])
        swapped = rounded(b"0.0616X-0.4X-0.25X-0.4X0.25")
        data = rows["GTS"].replace(b"%ADD10R,0.56X0.86*%", swapped)
        result = verify_layers(board, packed(dict(rows, GTS=data)))
        self.assertEqual(result["mask_differences"][0]["expansion_um"], [180.8, -119.2])

    def test_reject_bad_round_geometry_macro_or_layer(self):
        board, rows = records()
        valid = b"0.06X-0.25X-0.4X-0.25X0.4"
        for tool in (rounded(b"0X-0.25X-0.4X-0.25X0.4"),
                     rounded(b"-0.06X-0.25X-0.4X-0.25X0.4"),
                     rounded(b"0.06X0X-0.4X0X0.4"),
                     rounded(b"0.06X0.25X0X-0.25X0"),
                     rounded(b"0.06X-0.25X-0.4X-0.25X-0.4"),
                     rounded(b"0.06X-0.25X-0.4X0.25X0.4"),
                     rounded(b"0.06X-0.25X-0.4X-0.25001X0.4"),
                     rounded(b"0.06X-0.25X-0.4X-0.25"),
                     rounded(valid + b"X0"), rounded(valid, b""),
                     rounded(valid, ROUND_RECT.replace(b"4,1,4,", b"4,0,4,"))):
            data = rows["GTS"].replace(b"%ADD10R,0.56X0.86*%", tool)
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                verify_layers(board, packed(dict(rows, GTS=data)))
        for ext in ("GTL", "GTP"):
            tool = rounded(b"0.06X-0.22X-0.37X-0.22X0.37")
            data = rows[ext].replace(b"%ADD10R,0.5X0.8*%", tool)
            with self.subTest(ext=ext), self.assertRaisesRegex(ValueError, "焊盘尺寸"):
                verify_layers(board, packed(dict(rows, **{ext: data})))

    def test_circle_and_obround_top_pads_across_layers(self):
        for shape, size, aperture, mask in (
            ("circle", [500, 500], b"C,0.5", b"C,0.56"),
            ("oval", [500, 800], b"O,0.5X0.8", b"O,0.56X0.86"),
            ("oval", [800, 500], b"O,0.8X0.5", b"O,0.86X0.56"),
        ):
            board, rows = records()
            board["pads"][0].update(shape=shape, size=size)
            for ext in ("GTL", "GTP"):
                rows[ext] = rows[ext].replace(b"R,0.5X0.8", aperture)
            rows["GTS"] = rows["GTS"].replace(b"R,0.56X0.86", mask)
            with self.subTest(aperture=aperture):
                result = verify_layers(board, packed(rows))
                self.assertTrue(result["mask_match"] and result["paste_match"])
                for ext in ("GTL", "GTP", "GTS"):
                    damaged = rows[ext].replace(mask if ext == "GTS" else aperture, b"R,0.5X0.8")
                    with self.assertRaisesRegex(ValueError, "形状"):
                        verify_layers(board, packed(dict(rows, **{ext: damaged})))

    def test_reject_unverified_bottom_mounting_and_invalid_obround(self):
        board, rows = records()
        for change in (dict(parts=[dict(ref="Q4", side="Bottom")]),
                       dict(pads=[dict(board["pads"][0], side="Bottom"), board["pads"][1]])):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "底面|顶面"):
                verify_layers(dict(board, **change), packed(rows))
        board["pads"][0]["shape"] = "oval"
        rows["GTP"] = rows["GTP"].replace(b"R,0.5X0.8", b"O,0.5X0.8")
        rows["GTS"] = rows["GTS"].replace(b"R,0.56X0.86", b"O,0.56X0.86")
        for replacement in (b"O,0.5", b"O,0.5X0.5", b"O,0.8X0.5", b"O,0.5X0.8X0.1",
                            b"O,0X0.8", b"O,0.5X-0.8", b"C,0.5X0.8"):
            modified = rows["GTL"].replace(b"R,0.5X0.8", replacement)
            with self.subTest(aperture=replacement), self.assertRaises(ValueError):
                verify_layers(board, packed(dict(rows, GTL=modified)))

    def test_through_pad_obround_requires_both_layers_and_no_paste(self):
        board, rows = records()
        board["pads"][1].update(shape="oval", size=[1000, 1200])
        for ext in ("GTL", "GBL"):
            rows[ext] = rows[ext].replace(b"C,1.0", b"O,1.0X1.2")
        for ext in ("GTS", "GBS"):
            rows[ext] = rows[ext].replace(b"C,1.06", b"O,1.06X1.26")
        result = verify_layers(board, packed(rows))
        self.assertTrue(result["mask_match"])
        self.assertEqual(result["layers"]["GTP"]["flashes"], 1)
        for ext in ("GBL", "GBS"):
            broken = rows[ext].replace(b"O,1.0", b"R,1.0")
            with self.subTest(layer=ext), self.assertRaisesRegex(ValueError, "形状"):
                verify_layers(board, packed(dict(rows, **{ext: broken})))

    def test_two_sides_preserve_network_and_variable_width(self):
        board, layers = records()
        for width in (230, 250):
            board["pads"][0]["ref"] = "X" + str(width)
            board["lines"][0][2] = width
            rows = dict(layers, GTL=layers["GTL"].replace(b"0.23", str(width/1000).encode()))
            original = deepcopy(board)
            result = verify_layers(board, packed(rows))
            self.assertTrue(result["mask_match"] and result["paste_match"] and result["copper_match"])
            self.assertEqual(result["layers"]["GBL"], dict(flashes=2, tracks=1))
            self.assertFalse(result["release_allowed"])
            self.assertEqual(board, original)

    def test_different_mask_reports_geometry_and_rounding(self):
        board, layers = records()
        layers["GBS"] = layers["GBS"].replace(b"1.06", b"1.0616")
        result = verify_layers(board, packed(layers))
        self.assertFalse(result["mask_match"])
        self.assertEqual(result["mask_differences"], [
            dict(layer="GBS", ref="P3", pin="1", at_um=[4100, 1300], expected_um=30,
                 expansion_um=[30.8, 30.8], delta_um=[.8, .8], radius_um=0)])

    def test_changed_position_shape_duplicate_or_missing_copper(self):
        board, layers = records()
        for ext, old, new in (
            ("GTL", b"0.23", b"0.24"),
            ("GTL", b"120000", b"120100"),
            ("GBL", b"G01X200000Y130000D03*", b""),
            ("GTL", b"M02*", b"G01X130000Y150000D01*\nM02*"),
            ("GTL", b"M02*", b"G01X120000Y130000D03*\nM02*"),
            ("GTL", b"G75*", b"G75*\n%LPC*%"),
            ("GBL", b"0.7", b"0.71"),
            ("GBL", b"M02*", b""),
            ("GBS", b"410000", b"420000"),
            ("GTS", b"%ADD10", b"%AMRoundRect*1,1,0*%\n%ADD10"),
            ("GTP", b"0.8", b"0.81"),
        ):
            rows = {**layers, ext: layers[ext].replace(old, new, 1)}
            with self.subTest(ext=ext, old=old), self.assertRaises(ValueError):
                verify_layers(board, packed(rows))

    def test_archive_members_and_layer_transfer(self):
        board, layers = records()
        for rows in ({**layers, "G1": layers["GTL"]},
                     {**layers, "another.GBL": layers["GBL"]},
                     {k: v for k, v in layers.items() if k != "GTP"},
                     dict(layers, GTL=layers["GBL"], GBL=layers["GTL"])):
            with self.assertRaises(ValueError):
                verify_layers(board, packed(rows))
        with self.assertRaises(ValueError):
            verify_layers(board, packed(layers)[:-100])
