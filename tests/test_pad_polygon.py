"""Independent hand-dimensioned native paths, SDK measurements and rounded contours."""

from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from copperpact.board_source import _pad, source
from copperpact.pad_polygon import bounds
from tests.test_board_chain import profile, save, sheet


PATH = [-100, -20, "L", -40, -20, -40, -10, -20, -10, -20, 10, -40, 10,
        -40, 20, -100, 20, -100, -20]
POINTS = [[-2540, -508], [-1016, -508], [-1016, -254], [-508, -254],
          [-508, 254], [-1016, 254], [-1016, 508], [-2540, 508], [-2540, -508]]


def native(pin="1"):
    row = dict(num=pin, padType="NORMAL", plated=True, specialPad=[], layerId=1,
               centerX=-50, centerY=0, padAngle=0, relativeAngle=0, hole=None,
               padOffsetX=.004, padOffsetY=-.003, defaultPad=dict(padType="POLYGON", path=PATH[:]))
    geom = [pin, "POLYGON", "NORMAL", True, -50, 0, 0, 80, 40, [1]]
    return row, geom


def metric():
    return dict(pin="1", net="A", shape="polygon", drill=0, at=[-1270, 0],
                size=[2032, 1016], polygon=deepcopy(POINTS))


class PolygonPad(unittest.TestCase):
    def test_offset_anchor_and_reversed_winding(self):
        row, geom = native()
        saved = deepcopy(row)
        self.assertEqual(_pad(row, geom, "A"), metric())
        self.assertEqual(row, saved)
        pad = metric()
        for vertices in (POINTS, POINTS[::-1], POINTS[:1]+[[-1500, -508]]+POINTS[1:]):
            self.assertEqual(bounds(dict(pad, polygon=vertices)), [-2540, -508, -508, 508])
        row["defaultPad"]["path"][3:7] = [-45, -20, -45, -10]
        changed = _pad(row, geom, "A")
        self.assertEqual(changed["polygon"][1:3], [[-1143, -508], [-1143, -254]])
        self.assertEqual(changed["size"], pad["size"])

    def test_many_slanted_edges_and_different_pin(self):
        row, geom = native("14")
        # Parabolic lower boundary, inward notch in the sloping upper edge.
        points = [[5*x, x*x] for x in range(-63, 64)] + [[0, 3000], [-315, 3969]]
        row["defaultPad"]["path"] = points[0]+["L"]+[n for p in points[1:] for n in p]
        row.update(centerX=50, centerY=1700)
        geom[4:9] = [50, 1700, 0, 630, 3969]
        pad = _pad(row, geom, "other")
        self.assertEqual((pad["pin"], pad["net"], pad["at"]), ("14", "other", [1270, 43180]))
        self.assertEqual(bounds(pad), [-8001, 0, 8001, 100813])
        self.assertEqual(len(pad["polygon"]), 129)
        self.assertEqual(pad["polygon"][-2], [0, 76200])

    def test_sheet_binds_actual_extents_and_manufacturer(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        job, obs, records = sheet()
        row, geom = native()
        records[5] = "PAD", row
        obs["parts"][0]["geometry"][0] = geom
        root = save(Path("runs/drawing-poly"), job, obs, records)
        settings = profile()
        settings["placement"] = {"J7": {"rotation": 270}}
        _, spec = source(root, settings)
        part = spec["parts"][0]
        self.assertEqual(part["pads"][0], metric())
        self.assertEqual(part["box"], [-2540, -1042, 2312, 1042])
        self.assertEqual(part["rotation"], 270)
        records[1][1]["attributes"]["Manufacturer Part"] += "_other"
        bad = save(Path("runs/drawing-mismatch"), job, obs, records)
        with self.assertRaisesRegex(ValueError, "制造商料号"):
            source(bad, settings)

    def test_refuse_bad_identity_layer_and_measurements(self):
        row, geom = native()
        for edit in (dict(num="2"), dict(layerId=True), dict(layerId=12), dict(plated=1),
                     dict(relativeAngle=90), dict(padAngle=90), dict(padOffsetY=.02),
                     dict(specialPad=[1]), dict(padType="VIA"), dict(centerY=.001),
                     dict(hole=dict(holeType="ROUND", width=0, height=0)),
                     dict(hole=dict(holeType="ROUND", width=5, height=5)),
                     dict(defaultPad=dict(row["defaultPad"], radius=1))):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                _pad(dict(row, **edit), geom, None)
        for i, value in ((0, "9"), (1, "RECT"), (2, "OTHER"), (3, 1), (4, -51),
                         (5, False), (6, False), (7, 80.0001), (8, 39.999), (9, [True]), (9, [1, 2])):
            changed = geom[:]
            changed[i] = value
            with self.subTest(i=i, value=value), self.assertRaises(ValueError):
                _pad(row, changed, None)

    def test_refuse_invalid_native_paths_and_topology_loss(self):
        row, geom = native()
        for path in ([PATH], PATH[:-2], PATH[:-1], PATH[:2]+["ARC"]+PATH[3:], PATH[:4]+[True]+PATH[5:],
                     PATH[:3]+[-99.999, -20]+PATH[3:],   # Short segment collapses.
                     PATH[:3]+[-70, -19.999]+PATH[3:],   # A corner becomes collinear.
                     PATH[:3]+[-70, -20, -80, -20]+PATH[3:]):
            with self.subTest(path=path), self.assertRaises(ValueError):
                _pad(dict(row, defaultPad=dict(padType="POLYGON", path=path)), geom, None)
        # An off-edge raw point becomes a boundary anchor on the integer grid.
        row.update(centerX=-20.001)
        geom[4] = -20.001
        with self.assertRaisesRegex(ValueError, "锚点"):
            _pad(row, geom, None)

    def test_refuse_bad_metric_fields_notch_edge_crossing_and_backtrack(self):
        pad = metric()
        for edit in (dict(shape="rect"), dict(drill=False), dict(drill=1), dict(size=[2033, 1016]),
                     dict(at=[-800, 300]), dict(at=[-508, 0]), dict(at=POINTS[0]), dict(at=[0, 0]),
                     dict(at=[-1270, False]), dict(polygon=POINTS[:-1]), dict(polygon=None),
                     dict(polygon=POINTS[:1]+[[-2400.0, -508]]+POINTS[1:]),
                     dict(polygon=POINTS[:2]+[POINTS[0]]+POINTS[2:]),
                     dict(polygon=[POINTS[0], POINTS[4], POINTS[7], POINTS[3], POINTS[0]]),
                     dict(polygon=POINTS[:3]+[[-2000, -508]]+POINTS[3:]),
                     dict(polygon=POINTS[:2]+[[-1100, -508]]+POINTS[2:]),
                     dict(polygon=POINTS[:1]+[[x, -508] for x in range(-2500, -2200)]+POINTS[1:])):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                bounds(dict(pad, **edit))
