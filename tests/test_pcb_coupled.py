"""Small independent geometry and failure controls for grouped preview."""
from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_coupled import coupled


def pad(key, net, x, y, face=1):
    return [key, net, face, x, y, x-110, y-110, x+110, y+110]


def pair(first="amber", second="green", left="north"):
    return dict(unit="um", board=[18500, 11000], window=[2000, 1000, 13500, 9000],
                edge=300, gap=130, min_width=130, pitch=100, budget=5000,
                via=[550, 270, 120, 160, 850], lines=[], vias=[], keepouts=[],
                transitions=[],
                pads=[pad(left, first, 3000, 5000), pad("east", first, 12000, 5000),
                      pad("low", second, 3000, 4400), pad("west", second, 12000, 4400)],
                paths=[["surface", [left, "east"], [1], 140, 9000],
                       ["surface", ["low", "west"], [1], 140, 9000]],
                pairs=[[0, 1, 600, 0, 9000, 0, 0]])


def transfer():
    s = pair()
    s.update(paths=[["path", ["north", "port", "east"], [1, 2], 140, 12500]],
             transitions=[["port", "north", [5000, 4100, 7000, 5900]]],
             pairs=[])
    s["pads"][1][2] = 2
    return s


class Coupled(TestCase):
    def test_explicit_geometry_and_relabel(self):
        for p, q, start in (("cloud", "moon", "left"), ("w", "k", "X")):
            s = pair(p, q, start)
            keep = deepcopy(s)
            report = coupled(s)
            self.assertEqual(s, keep)
            self.assertEqual(coupled(s), report)
            self.assertFalse(report["release_allowed"])
            self.assertEqual(report["status"], "review_required")
            self.assertEqual(report["lines"], [
                [p, 1, 140, 3000, 5000, 12000, 5000],
                [q, 1, 140, 3000, 4400, 12000, 4400]])
            self.assertEqual(report["pairs"], [
                dict(paths=[0, 1], matched_um=9000, skew_um=0, total_skew_um=0,
                     via_counts=[0, 0])])

    def test_obstacle_enters_window_without_endpoints(self):
        s = pair()
        s["pads"].append(pad("guard", "spare", 7000, 300, 1))
        s["lines"] = [["spare", 1, 190, 7000, 300, 7000, 9800]]
        failed = coupled(s)
        self.assertEqual(failed["status"], "rejected")
        self.assertEqual(failed["lines"], [])
        self.assertEqual(failed["vias"], [])
        s["lines"][0][1] = 2
        self.assertFalse(coupled(s)["violations"])

    def test_crystal_same_layer_and_length(self):
        s = pair()
        s.update(paths=s["paths"][:1], pairs=[], keepouts=[[6300, 4550, 7000, 5750]])
        report = coupled(s)
        self.assertEqual(report["violations"], [dict(kind="length", path=0)])
        self.assertFalse(report["lines"])
        s["paths"][0][-1] = 12500
        q = coupled(s)
        self.assertEqual({a[1] for a in q["lines"]}, {1})
        self.assertFalse(q["vias"])
        self.assertGreater(q["paths"][0]["length_um"], 9000)
        s["keepouts"] = [[6300, 1000, 7000, 9000]]
        self.assertEqual(coupled(s)["violations"][0]["kind"], "blocked")

    def test_different_gap_or_minimum_overlap(self):
        for constraint in ([0, 1, 650, 0, 8500, 0], [0, 1, 600, 0, 9001, 0]):
            result = coupled(dict(pair(), pairs=[constraint]))
            self.assertIn("pair", [item["kind"] for item in result["violations"]])
            self.assertFalse(result["lines"] or result["vias"])

    def test_via_window_and_blocked_centre(self):
        s = transfer()
        r = coupled(s)
        self.assertEqual(r["vias"], [["amber", 6000, 5000, 550, 270]])
        self.assertEqual({a[1] for a in r["lines"]}, {1, 2})
        s["pads"].append(pad("NC", None, 6000, 5000, 2))
        moved = coupled(s)
        self.assertEqual(len(moved["vias"]), 1)
        _, x, y, *_ = moved["vias"][0]
        self.assertGreater((x-6000)**2 + (y-5000)**2, 435**2)
        self.assertTrue(5000 <= x <= 7000 and 4100 <= y <= 5900)
        s["keepouts"] = [[5000, 4100, 7000, 5900]]
        with self.assertRaises(ValueError):
            coupled(s)

    def test_tuning_shorter_lane(self):
        s = pair()
        s["pads"][3] = pad("west", "green", 11800, 4400)
        s["paths"][1][-1] = 9001
        s["pairs"] = [[0, 1, 600, 310, 7000, 1, 1]]
        result = coupled(s)
        self.assertFalse(result["violations"])
        self.assertGreater(len(result["lines"]), 2)
        self.assertLessEqual(result["pairs"][0]["skew_um"], 1)

    def test_total_includes_branches(self):
        s = pair()
        s["pads"].append(pad("probe", "amber", 12000, 7000))
        s["paths"].append(["surface", ["east", "probe"], [1], 140, 2100])
        result = coupled(s)
        self.assertEqual(result["pairs"][0]["skew_um"], 0)
        self.assertEqual(result["pairs"][0]["total_skew_um"], 2000)
        self.assertEqual(result["violations"][0]["kind"], "total")
        self.assertFalse(result["lines"])

    def test_mismatched_total_via_count_even_within_length_budget(self):
        s = pair()
        for path in s["paths"]:
            path[0] = "path"
        s["pairs"][0][-1] = 5000
        s["pads"].append(pad("probe", "amber", 12000, 7300, 2))
        s["transitions"].append(["jump", "east", [11500, 5800, 12500, 6500]])
        s["paths"].append(["path", ["east", "jump", "probe"], [1, 2], 140, 3500])
        result = coupled(s)
        self.assertEqual(result["pairs"][0]["via_counts"], [1, 0])
        self.assertEqual(result["violations"], [dict(kind="total", paths=[0, 1])])
        self.assertFalse(result["lines"] or result["vias"])

    def test_invalid_requests(self):
        for change in (dict(pairs=[[0, 1, 250, 0, 2000, 0]]),
                       dict(pairs=[[0, 1, 600, 0, 2000, 0, None]]),
                       dict(pairs=[[0, 1, 600, 0, 2000, 0]]*2),
                       dict(window=[-1, 200, 8000, 8000]), dict(budget=False),
                       dict(paths=[["path", ["north", "missing"], [1], 140, 9900]]),
                       dict(paths=[["surface", ["north", "west"], [1], 140, 9900]]),
                       dict(pads=pair()["pads"]+[pad("lost", "amber", 8200, 7200)]),
                       dict(lines=[["green", 1, 140, 3000, 4400, 3300, 4400]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                coupled(dict(pair(), **change))
        s = transfer()
        s["paths"][0][0] = "surface"
        with self.assertRaises(ValueError):
            coupled(s)

    def test_pair_changed_layer_rejected(self):
        s = pair()
        s["pads"][2][2] = s["pads"][3][2] = 2
        s["paths"][1][2] = [2]
        with self.assertRaises(ValueError):
            coupled(s)

    def test_segment_widths_preserve_full_path_matching_and_names(self):
        for p, n in (("sky", "snow"), ("field", "sand")):
            s = pair(p, n)
            for i, (net, y) in enumerate(((p, 5000), (n, 4400))):
                mid = "tap" + str(i)
                s["pads"].append(pad(mid, net, 5879, y))
                path = s["paths"][i]
                path[1].insert(1, mid)
                path[2].append(1)
                path[3] = [140, 320]
            original = deepcopy(s)
            report = coupled(s)
            self.assertEqual(s, original)
            self.assertEqual(report["status"], "review_required")
            self.assertEqual(report["pairs"][0]["matched_um"], 9000)
            self.assertEqual(report["pairs"][0]["total_skew_um"], 0)
            self.assertEqual(report["paths"], [dict(length_um=9000)]*2)
            for net in (p, n):
                self.assertEqual([(w, x, u) for name, _, w, x, _, u, _ in report["lines"]
                                  if name == net], [(140, 3000, 5879), (320, 5879, 12000)])
            s["paths"][0][4] = 8999
            failed = coupled(s)
            self.assertEqual(failed["violations"], [dict(kind="length", path=0)])
            self.assertFalse(failed["lines"] or failed["vias"])

    def test_segment_widths_at_transition_and_obstacle(self):
        s = transfer()
        s["paths"][0][3] = [140, 340]
        r = coupled(s)
        self.assertEqual([(q[1], q[2]) for q in r["lines"]], [(1, 140), (2, 340)])
        self.assertEqual(len(r["vias"]), 1)
        s["pads"].append(pad("foreign", "other", 9000, 5370, 2))
        # Only the widened second leg needs to leave the straight corridor.
        wide = coupled(s)
        self.assertFalse(wide["violations"])
        self.assertGreater(wide["paths"][0]["length_um"], 9000)
        s["paths"][0][3][1] = 140
        self.assertEqual(coupled(s)["paths"][0]["length_um"], 9000)

    def test_invalid_width_profile(self):
        for width in ([140], [140, 170, 140], [True, 180], [140, 129], [140, 160.0], []):
            s = transfer()
            s["paths"][0][3] = width
            with self.subTest(width=width), self.assertRaises(ValueError):
                coupled(s)
        s = pair()
        s["paths"][0][3] = [140]
        self.assertFalse(coupled(s)["violations"])
        s["paths"][0][3] = [145]
        with self.assertRaises(ValueError):
            coupled(s)
        for path in s["paths"]:
            path[3] = [471]
        with self.assertRaises(ValueError):
            coupled(s)

    def test_reverse_section_cannot_count_as_length(self):
        s = pair()
        for row, y, net, middle in zip(s["paths"], (5000, 4400),
                                        ("amber", "green"), ("mp", "mn")):
            s["pads"].append(pad(middle, net, 12500, y))
            row[1].insert(1, middle)
            row[2].append(1)
            row[4] = 12000
        report = coupled(s)
        self.assertIn("loop", [r["kind"] for r in report["violations"]])
        self.assertFalse(report["lines"])
