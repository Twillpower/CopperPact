"""Independent small boards. No fixtures, installed CAD tools or board libraries."""
from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_batch import _copper, batch


def pad(key, net, x, y, layer=1):
    return [key, net, layer, x, y, x-125, y-125, x+125, y+125]


def fixture(net="alpha", left="left", right="right", width=150):
    return dict(unit="um", board=[10000, 6000], edge=240, gap=140, min_width=140,
                pitch=200, budget=8000, via=[560, 280, 120, 180, 950], keepouts=[],
                pads=[pad(left, net, 1000, 3000), pad(right, net, 9000, 3000)],
                jobs=[[net, [width], 2]], connected=[], lines=[], vias=[], preferred=[])


class Batch(TestCase):
    def test_straight_replay_and_renaming(self):
        for spec in (fixture(), fixture("alt", "west", "east", 240)):
            original = deepcopy(spec)
            result = batch(spec)
            self.assertEqual(spec, original)
            self.assertEqual(batch(spec), result)
            self.assertFalse(result["release_allowed"])
            self.assertFalse(result["remaining"] or result["vias"])
            self.assertEqual(len(result["routes"]), 1)
            n, widths, _ = spec["jobs"][0]
            self.assertEqual(result["lines"], [[n, 1, widths[0], 1000, 3000, 9000, 3000]])

    def test_overpass_and_prohibited_change_of_layer(self):
        spec = fixture()
        spec["pads"].append(pad("wall", "other", 5000, 1000))
        spec["lines"] = [["other", 1, 200, 5000, 250, 5000, 5750]]
        result = batch(spec)
        self.assertFalse(result["remaining"])
        self.assertEqual(result["unselected"], ["other"])
        self.assertEqual(len(result["vias"]), 2)
        self.assertIn(2, {line[1] for line in result["lines"]})
        for _, x, y, diam, drill in result["vias"]:
            self.assertGreater(abs(x-5000), 100+diam/2+spec["gap"])
            self.assertGreater(min(abs(x-1000), abs(x-9000)), diam/2+125)
        spec["jobs"][0][2] = 1
        self.assertIn("alpha", batch(spec)["remaining"])

    def test_keepout_on_both_faces_and_bounded_search(self):
        spec = fixture()
        spec["keepouts"] = [[4700, 0, 5300, 6000]]
        result = batch(spec)
        self.assertFalse(result["routes"] or result["lines"] or result["vias"])
        self.assertEqual(len(result["remaining"]["alpha"]), 2)
        self.assertFalse(batch(dict(fixture(), budget=1))["routes"])

    def test_priority_net_and_existing_group(self):
        spec = fixture()
        spec["pads"] += [pad("branch", "alpha", 5000, 1400),
                         pad("hole", "alpha", 1700, 1400, 0)]
        spec["connected"] = [["left", "hole"]]
        spec["preferred"] = [["right", "left"]]
        result = batch(spec)
        self.assertEqual(len(result["routes"]), 2)
        first = result["routes"][0]
        self.assertEqual({first["a"], first["b"]}, {"left", "right"})
        self.assertFalse(result["remaining"])

    def test_off_grid_and_no_connect(self):
        spec = fixture()
        spec["pads"][0] = pad("left", "alpha", 1215, 3052)
        spec["pads"].append(pad("floating", None, 5000, 3000))
        result = batch(spec)
        self.assertFalse(result["remaining"])
        self.assertTrue(any([1215, 3052] in (l[3:5], l[5:]) for l in result["lines"]))
        for _, layer, width, x, y, u, v in result["lines"]:
            self.assertTrue(x == u or y == v or abs(x-u) == abs(y-v))
            if layer == 1 and min(x, u) <= 5000 <= max(x, u) and x != u:
                value = y + (v-y)*(5000-x)/(u-x)
                self.assertGreaterEqual(abs(value-3000), 125+spec["gap"]+width/2)

    def test_same_net_union_preserves_new_width_and_other_layer(self):
        a = ["n", 1, 150, 0, 0, 400, 400]
        b = ["n", 1, 170, 800, 800, 300, 300]
        c = ["n", 2, 150, 0, 0, 400, 400]
        old = [["n", 1, 200, 0, 0, 100, 100]]
        self.assertEqual(_copper(old, [dict(lines=[a, b, c, a])]),
                         [["n", 1, 150, 100, 100, 300, 300],
                          ["n", 1, 170, 300, 300, 800, 800], c])

    def test_errors(self):
        for delta in (dict(gap=True), dict(via=[550, 300, 130, 200, 900]),
                      dict(pitch=1), dict(unit="mm"), dict(connected=[["fake"]]),
                      dict(preferred=[["left", "right"], ["right", "left"]]),
                      dict(jobs=[["alpha", [100], 1]]), dict(jobs=[["other", [150], 1]])):
            with self.assertRaises(ValueError):
                batch(dict(fixture(), **delta))
        spec = fixture()
        spec["pads"].append(pad("unknown", None, 5000, 5000))
        with self.assertRaises(ValueError):
            batch(dict(spec, connected=[["left", "unknown"]]))
