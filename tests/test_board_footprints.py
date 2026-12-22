"""Independent pad dimensions and archived SDK readback comparisons."""

from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from copperpact.board_source import _pad, source
from tests.test_board_chain import profile, save, sheet


def footprint(shape, w, h, angle=0):
    pad = dict(num="9", centerX=-20, centerY=15, padAngle=angle, layerId=1, hole=None,
               padOffsetX=0, padOffsetY=0, plated=True, specialPad=[], padType="NORMAL",
               defaultPad=dict(padType=shape, width=w, height=h))
    geometry = ["9", shape, "NORMAL", True, -20, 15, angle, w, h, [1]]
    return pad, geometry


class Footprints(unittest.TestCase):
    def test_circle_obround_axis_and_zero_hole_marker(self):
        for typ, width, angle, shape, size in (
            ("ELLIPSE", 40, 0, "circle", [1016, 1016]),
            ("OVAL", 20, 90, "oval", [1016, 508]),
            ("OVAL", 20, 180, "oval", [508, 1016]),
            ("OVAL", 20, 270, "oval", [1016, 508]),
            ("RECT", 20, 0, "rect", [508, 1016]),
        ):
            for marker in (None, dict(holeType="ROUND", width=0, height=0)):
                row, geom = footprint(typ, width, 40, angle)
                row["hole"] = marker
                original = deepcopy(row)
                self.assertEqual(_pad(row, geom, "signal"),
                                 dict(pin="9", at=[-508, 381], size=size, net="signal", shape=shape, drill=0))
                self.assertEqual(row, original)

    def test_invalid_holes_and_observation_layers(self):
        for hole in (dict(holeType="ROUND", width=0, height=1),
                     dict(holeType="ROUND", width=0.001, height=0.001),
                     dict(holeType="ROUND", width=False, height=False),
                     dict(holeType="SLOT", width=0, height=0)):
            row, geom = footprint("RECT", 30, 40)
            with self.subTest(hole=hole), self.assertRaises(ValueError):
                _pad(dict(row, hole=hole), geom, None)
        row, geom = footprint("OVAL", 30, 40)
        row["hole"] = dict(holeType="ROUND", width=0, height=0)
        with self.assertRaises(ValueError):
            _pad(row, geom[:-1] + [[1, 2]], None)
        with self.assertRaises(ValueError):
            _pad(dict(row, layerId=12), geom, None)
        row.update(layerId=12, hole=dict(holeType="ROUND", width=10, height=10))
        geom[-1] = [1, 2, *range(15, 47)]
        self.assertEqual(_pad(row, geom, None)["drill"], 254)
        row["hole"]["holeType"] = "SLOT"
        with self.assertRaises(ValueError):
            _pad(row, geom, None)

    def test_unsupported_shapes_cannot_be_rounded_into_supported_ones(self):
        for shape, w, h, angle in (("ELLIPSE", 30, 40, 0), ("ELLIPSE", 30, 30.001, 0),
                                   ("OVAL", 30, 30, 0), ("OVAL", 30, 40, 45),
                                   ("OVAL", 0, 40, 0), ("RECT", -30, 40, 0)):
            row, geom = footprint(shape, w, h, angle)
            with self.subTest(row=row), self.assertRaises(ValueError):
                _pad(row, geom, "N")
        row, geom = footprint("POLYGON", 35, 40)
        row["defaultPad"] = dict(padType="POLYGON", path=[0, 0, "L", 1, 0, 1, 1, 0, 0])
        with self.assertRaisesRegex(ValueError, "形状|多边形"):
            _pad(row, geom, None)

    def test_bound_sheet_and_placement_options(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        job, obs, records = sheet()
        for i in (0, 1):
            pad = records[5+i][1]
            pad.update(defaultPad=dict(padType="OVAL", width=40, height=30),
                       hole=dict(holeType="ROUND", width=0, height=0))
            obs["parts"][0]["geometry"][i][1] = "OVAL"
        root = save(Path("runs/drawing-shape"), job, obs, records)
        settings = profile()
        settings["placement"] = {"J7": dict(rotations=[90, 270], side="Bottom"),
                                 "J9": dict(rotation=180, side="Top")}
        _, spec = source(root, settings)
        a, b = spec["parts"]
        self.assertEqual((a["rotations"], a["side"]), ([90, 270], "Bottom"))
        self.assertEqual((b["rotation"], b["side"]), (180, "Top"))
        self.assertEqual([p["shape"] for p in a["pads"]], ["oval", "oval"])
        self.assertEqual(a["pads"][0]["size"], [762, 1016])
        settings["placement"]["J7"]["rotations"].clear()
        self.assertEqual(a["rotations"], [90, 270])
        for changes in (dict(rotation=0, rotations=[90]), dict(rotations=[]),
                        dict(rotation=True), dict(rotation=360), dict(side="Other")):
            settings["placement"] = {"J7": changes}
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                source(root, settings)
