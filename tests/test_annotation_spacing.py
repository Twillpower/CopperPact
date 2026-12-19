"""New-sheet fallback must clear neighbouring fields without changing valid layouts.

Exercise synthetic rows with no device catalogue. Preserve order, orientation,
pin assignments, the clearance checks and rejection of impossible page sizes.
"""
from unittest import TestCase
from unittest.mock import patch

from copperpact.layout import compose
from copperpact.placement import attributes, bounds, text_width
from copperpact.routing import preview_routes


def bank(names):
    parts = {f"item{i}": dict(ref=f"X{i+1}", code="pair", pins=["H", "L"],
                              binding=dict(name=name)) for i, name in enumerate(names)}
    shapes = dict(pair=dict(body=[-4,-5,4,5], pins=[[0,20,"top"],[0,-20,"bottom"]]))
    rules = dict(sections=[["Bank", [list(parts)]]], rotation={k:0 for k in parts},
                 rails={"H":"Power", "L":"AnalogGround"})
    return dict(parts=parts, page=compose(parts, rules, {}, shapes=shapes))


class AnnotationSpacingTests(TestCase):
    def test_long_models_get_clearance_all_along_a_row(self):
        for names in (["W"*16]*3, ["i"*42, "short", "second"]):
            job = bank(names)
            self.assertEqual(len(preview_routes(job)), 6)
            shape = job["page"]["shapes"]["pair"]
            parts = list(job["parts"].values())
            for a,b in zip(parts, parts[1:]):
                label_x = attributes(a,shape)[1][0]
                self.assertLess(label_x+text_width(a["binding"]["name"]), bounds(b,shape)[0])
            self.assertTrue(all(p["rotation"] == 0 and p["pins"] == ["H","L"] for p in parts))

    def test_no_reflow_for_a_routable_row(self):
        with patch("copperpact.compact._spread", side_effect=AssertionError("unnecessary retry")):
            self.assertEqual(len(preview_routes(bank(["X"]*3))), 6)

    def test_impossible_gutter_does_not_waive_geometry_checks(self):
        with self.assertRaises(ValueError):
            preview_routes(bank(["W"*65]*3))
