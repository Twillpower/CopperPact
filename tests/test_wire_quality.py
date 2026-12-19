"""Independent measurements from hand-specified native segment pairs."""
from copy import deepcopy
import unittest

from copperpact.wire_quality import quality


class WireQualityTests(unittest.TestCase):
    def test_split_straight_and_two_elbows(self):
        # Length 10+15+20+5. The first horizontal split is not a bend.
        sheet = {"wires":[dict(id="a", line=[
            10,0,0,0, 25,0,10,0, 25,20,25,0, 30,20,25,20])]}
        self.assertEqual(quality(sheet), dict(length=50, segments=4, bends=2,
                                              junctions=0, crossings=0))
        self.assertEqual(quality({"wires":[]}), dict(length=0, segments=0, bends=0,
                                                    junctions=0, crossings=0))

    def test_tree_and_interior_crossings(self):
        # Horizontal trunk (30), upper arm (15+10), and a separate vertical
        # wire (30) crossing the trunk and the arm strictly inside both.
        tree = dict(id="T", line=[0,0,15,0, 15,0,30,0, 15,0,15,15, 15,15,25,15])
        other = dict(id="V", line=[20,-5,20,25])
        obs = dict(wires=[tree,other])
        original = deepcopy(obs)
        self.assertEqual(quality({"wires":[tree]}), dict(length=55, segments=4, bends=1,
                                                       junctions=1, crossings=0))
        expected = dict(length=85, segments=5, bends=1, junctions=1, crossings=2)
        self.assertEqual(quality(obs), expected)
        self.assertEqual(obs, original)
        shuffled = dict(wires=[
            dict(id="renamed", line=[20,25,20,-5]),
            dict(id="other", line=[25,15,15,15, 30,0,15,0, 15,15,15,0, 15,0,0,0])
        ])
        self.assertEqual(quality(shuffled), expected)

    def test_shared_endpoints_across_ids(self):
        wires = [dict(id="left", line=[0,0,-10,0]), dict(id="up", line=[0,15,0,0])]
        self.assertEqual(quality(dict(wires=wires)), dict(length=25, segments=2, bends=1,
                                                         junctions=0, crossings=0))
        for ident, end in (("right",[15,0]), ("down",[0,-15])):
            wires.append(dict(id=ident, line=[0,0,*end]))
            self.assertEqual(quality(dict(wires=wires)),
                             dict(length=25+15*(len(wires)-2), segments=len(wires),
                                  bends=0, junctions=1, crossings=0))

    def test_no_rounding_or_invalid_segments(self):
        result = quality(dict(wires=[dict(id="only", line=[0.0,5,10,5.0])]))
        self.assertIs(type(result["length"]), int)
        self.assertEqual(result["length"], 10)
        for line in ([], None, [0,0,5], [0,0,0,0], [0,0,5,5], [False,0,5,0],
                     [0,0,5.1,0], [0,0,float("inf"),0], [0,0,float("nan"),0],
                     [0,0,"5",0], [0,0,5,0, 5,0,0,0], [0,0,5,0, 10,0,15,0],
                     [0,0,5,0, 5,0,5,5, 5,5,0,5, 0,5,0,0]):
            with self.subTest(line=line), self.assertRaises(ValueError):
                quality(dict(wires=[dict(id="a", line=line)]))

    def test_repeated_ids_and_overlapping_geometry(self):
        base = dict(id="a", line=[0,0,20,0])
        for other in (dict(id="a", line=[0,10,20,10]), dict(id="b", line=[20,0,0,0]),
                      dict(id="b", line=[15,0,25,0]), dict(id="b", line=[10,0,10,15]),
                      dict(line=[0,5,20,5]), None):
            with self.subTest(other=other), self.assertRaises(ValueError):
                quality(dict(wires=[base, other]))
        for missing in (None, {}, {"wires": None}):
            with self.assertRaises(ValueError):
                quality(missing)
