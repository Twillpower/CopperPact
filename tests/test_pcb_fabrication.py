from copy import deepcopy
from unittest import TestCase

from copperpact.contract import digest
from copperpact.pcb_fabrication import compare_lands, compare_reference, detours, neck_window, plan_mask
from tests.test_pcb_rules import board


class Manufacturing(TestCase):
    def test_shared_mask_conflict_and_missing_authority(self):
        s = board()
        s["pads"].append(dict(s["pads"][0], id="aux", box=[730, 100, 850, 400]))
        s["mask"] = dict(source="test", expansion=30, min_web=100, min_track=90)
        before = deepcopy(s)
        request = dict(board_sha256=digest(s), groups=[["P", "aux"], ["R"]],
                       guard=5, choices=[0, 20, 10])
        out = plan_mask(s, request)
        self.assertEqual(out["changes"], {"P": 10, "aux": 10})
        self.assertFalse(out["release_allowed"])
        self.assertEqual(before, s)
        for change in (dict(groups=[["P"]]), dict(choices=[25])):
            refusal = plan_mask(s, dict(request, **change))
            self.assertEqual(refusal["status"], "rejected")
            self.assertFalse(refusal["changes"])
        for change in (dict(groups=[["P"], ["P"]]), dict(groups=[["Q"]]), dict(guard=True)):
            with self.assertRaises(ValueError):
                plan_mask(s, dict(request, **change))
        s["pads"][0]["box"][0] += 1
        with self.assertRaises(ValueError):
            plan_mask(s, request)

    def test_route_budget_and_endpoints(self):
        u, v = [500, 500], [1500, 500]
        a, b = detours(u, v, [100, 600], 83)
        self.assertEqual(a, [u, [600, 400], [1400, 400], v])
        self.assertEqual(b[1], [600, 600])
        self.assertFalse(detours(u, v, [100], 82))
        self.assertEqual(detours(u, [1000, 1000], [100], 120)[0][1], [700, 500])
        with self.assertRaises(ValueError):
            detours(u, [800, 600], [100], 200)

    def test_spokes(self):
        self.assertEqual(neck_window(200, [320, 300, 230], [50, 100])["candidates"], [300, 320])
        self.assertEqual(neck_window(250, [295], [50])["status"], "rejected")
        with self.assertRaises(ValueError):
            neck_window(250, [310], [])

    def test_land_permutation_and_mismatch(self):
        for label in ("terminal", "different"):
            obs = dict(unit="um", source="observed",
                       lands=[[label, 50, 0, 150, 200], ["b", 250, 0, 350, 200]])
            ref = dict(obs, lands=deepcopy(obs["lands"][::-1]), tolerance=2, source="drawing")
            self.assertEqual(compare_lands(ref, obs)["status"], "review_required")
            obs["lands"][0][1] += 3
            out = compare_lands(ref, obs)
            self.assertEqual(out["differences"], {label: [3, 0, 0, 0]})
            obs["lands"][0][0] = "added"
            self.assertEqual(compare_lands(ref, obs)["missing"], [label])
            obs["lands"][0][0] = "b"
            with self.assertRaises(ValueError):
                compare_lands(ref, obs)

    def test_local_regression_despite_total_improvement(self):
        data = dict(gap_um=700, crossings=2, flags=4)
        before = {"first": data, "second": data}
        after = {"first": dict(data, gap_um=100), "second": dict(data, crossings=3)}
        self.assertEqual(compare_reference(before, after)["regressions"], {"second": ["crossings"]})
        self.assertEqual(compare_reference(before, before)["status"], "review_required")
        for table in ({}, dict(before, first=dict(data, flags=-1)), dict(before, second={})):
            with self.assertRaises(ValueError):
                compare_reference(before, table)
