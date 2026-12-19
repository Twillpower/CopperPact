import unittest
from unittest.mock import patch

from copperpact.pcb_profile import edge_returns, select_width


class ProfileTests(unittest.TestCase):
    def test_external_sites(self):
        sites = edge_returns([10, 30, 50, 70], 6, 16, 4, 8, 2)
        self.assertEqual(sites[0], [[14, 30], [14, 24]])
        self.assertEqual(sites[-1], [[50, 66], [56, 66]])
        self.assertEqual(len(sites), 12)
        self.assertFalse(edge_returns([0, 0, 30, 30], 7, 10, 20, 10, 2))
        for offset in [5, True, 6.2]:
            with self.assertRaises(ValueError):
                edge_returns([1, 1, 11, 11], offset, 10, 3, 8, 2)

    def test_screen_all_sections(self):
        def solve(spec):
            out = []
            for w, gap in spec["candidates"]:
                reasons = ["reference"] if w != 7 else ["mesh"]
                out.append(dict(ideal_ohm=60 + gap - w, blockers=reasons))
            return dict(sections=out)

        spec = dict(mode="differential", target=60)
        with patch("copperpact.pcb_profile.impedance", side_effect=solve):
            group = select_width(spec, [4, 6, 7, 8], [8, 16, 8], 9)
            self.assertEqual(group["width"], 6)
            self.assertFalse(group["release_allowed"])
            self.assertEqual(group["status"], "review_required")
            self.assertEqual(select_width(spec, [4, 6], [8], 6)["width"], 4)
            self.assertEqual(select_width(spec, [7], [14], 7)["status"], "rejected")
            self.assertEqual(select_width(spec, [4, 6], [8, 16], 5)["width"], 4)
            self.assertEqual(select_width(spec, [3, 4], list(range(5, 24)), 4)["width"], 4)

    def test_bad_constraints(self):
        for spans in ([], [0], [False], [4], [float("nan")]):
            with self.assertRaises(ValueError):
                select_width(dict(mode="differential"), [5], spans, 6)
        with self.assertRaises(ValueError):
            select_width(dict(mode="single"), [5], [7], 8)

    def test_single(self):
        profile = dict(unit="um", mode="single", height=130, copper=32, er=4.25,
                       coating=[24, 12, 24, 3.5], min_width=120, min_gap=120,
                       continuous_reference=True, tolerance_pct=15, target=50)
        result = select_width(profile, [140, 215, 300], [0], 300)
        self.assertEqual(result["width"], 215)
        self.assertFalse(result["release_allowed"])
