"""Verify directed strokes, including a rotated part with the left pin indexed."""

import unittest

from copperpact.footprint_patch import prepare
from tests.test_footprint_patch import LAYER, head, record


class OutlineWinding(unittest.TestCase):
    def setUp(self):
        self.board = dict(unit="um", board=[0, 0, 16000, 11000], vias=[],
                          parts=[dict(ref="P8", at=[8000, 5500], rotation=270)],
                          pads=[dict(ref="P8", pin=pin, drill=800, at=[8000, y],
                                     size=[1800, 1800], shape=shape)
                                for pin, y, shape in (("9", 6770, "rect"), ("8", 4230, "circle"))])
        self.source = dict(parts=[dict(ref="P8", footprint="header")])
        self.raw = (head("FOOTPRINT", "header") + LAYER +
                    record("POLY", "edge", layerId=3, width=7, locked=False,
                           path=[-87, -39, "L", 87, -39, 87, 39, -87, 39, -87, -39]) +
                    record("POLY", "index", layerId=3, width=7, locked=False, path=[0, -39, "L", 0, 39]))

    def plan(self, **args):
        index = dict(ref="P8", pin="9", outline="edge", divider="index", side="-y", rise=380, **args)
        settings = dict(width=160, gap=160, mask=45, indexes=[index])
        return prepare(self.raw, self.board, self.source, settings)[1]

    def test_reverse_frame_only(self):
        default = self.plan()
        clockwise = self.plan(winding="cw")
        before = default["indexes"][0]["strokes"]
        after = clockwise["indexes"][0]["strokes"]
        self.assertEqual(len(after), 6)
        self.assertEqual(before[4:], after[4:])
        self.assertEqual(default["changes"][1], clockwise["changes"][1])
        self.assertEqual(default["boxes"], clockwise["boxes"])
        self.assertGreater(sum(x*v-u*y for _, x, y, u, v in before[:4]), 0)
        self.assertLess(sum(x*v-u*y for _, x, y, u, v in after[:4]), 0)
        self.assertCountEqual(after[:4], [[w, u, v, x, y] for w, x, y, u, v in before[:4]])
        self.assertNotEqual(default["after_sha256"], clockwise["after_sha256"])

    def test_unknown_direction_rejected(self):
        for value in ("ccw", "CW", "", True, None, 1, ["cw"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.plan(winding=value)
