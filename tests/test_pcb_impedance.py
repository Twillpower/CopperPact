"""Uniform microstrip checks independent of any board geometry."""

from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_impedance import impedance


def profile(**kw):
    s = dict(unit="um", mode="single", height=100, copper=0, er=4,
             coating=[0, 0, 0, 1], min_width=60, min_gap=80, target=50,
             tolerance_pct=10, continuous_reference=True, candidates=[[200, 0]])
    return dict(s, **kw)


class Sections(TestCase):
    def test_thin_strip_and_scale(self):
        # Thin microstrip at w/h=2, er=4. Standard closed-form approximation:
        # ee=(er+1)/2+(er-1)/(2*sqrt(1+12h/w)), Z=120*pi/
        # (sqrt(ee)*(w/h+1.393+0.667*ln(w/h+1.444))) ~51 ohms.
        s = profile(candidates=[[100, 0], [200, 0], [300, 0]])
        old = deepcopy(s)
        out = impedance(s)
        self.assertEqual(s, old)
        self.assertFalse(out["release_allowed"])
        self.assertEqual(out["status"], "review_required")
        a, b, c = out["sections"]
        self.assertGreater(a["ideal_ohm"], b["ideal_ohm"])
        self.assertGreater(b["ideal_ohm"], c["ideal_ohm"])
        self.assertAlmostEqual(b["ideal_ohm"], 51, delta=1.6)
        self.assertEqual(b["blockers"], [])
        scaled = impedance(profile(height=240, candidates=[[480, 0]]))
        self.assertEqual(b["ideal_ohm"], scaled["sections"][0]["ideal_ohm"])

    def test_air_pair_spacing_and_invalid_reference(self):
        s = profile(mode="differential", target=130, er=1, copper=11,
                    candidates=[[165, 70], [165, 180]], continuous_reference=False)
        out = impedance(s)
        a, b = out["sections"]
        self.assertEqual(a["effective_er"], 1)
        self.assertLess(a["ideal_ohm"], b["ideal_ohm"])
        self.assertIn("fabrication", a["blockers"])
        self.assertNotIn("fabrication", b["blockers"])
        self.assertIn("reference", b["blockers"])
        self.assertEqual(out["status"], "rejected")

    def test_coated_and_uncoated(self):
        s = profile(mode="differential", target=100, er=3.8, copper=18,
                    candidates=[[155, 130]])
        bare = impedance(s)["sections"][0]
        coated = impedance(dict(s, coating=[15, 10, 20, 3.5]))["sections"][0]
        self.assertLess(coated["ideal_ohm"], bare["ideal_ohm"])
        self.assertLess(coated["mesh_delta_pct"], 2)

    def test_invalid_inputs(self):
        for patch in [dict(copper=-1), dict(height=True), dict(coating=[0, 0, 0, None]),
                      dict(unit="mil"), dict(mode="differential"), dict(er=float("inf")),
                      dict(candidates=[[145, 1]]), dict(continuous_reference="yes"),
                      dict(candidates=[]), dict(candidates=[[250, 0]]*25),
                      dict(candidates=[[3, 0]]), dict(extra="")]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                impedance(profile(**patch))
