"""Pad-aware, offline placement refinement on deliberately asymmetric parts."""
from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_refine import refine, verify


def example(name="S", weight=5):
    spec = dict(unit="um", board=[-500, -2800, 9000, 2800], gap=100, grid=100, edge=100,
                keepouts=[], parts=[
                    dict(ref="L", group="left", box=[-200,-250,300,250], nets=["a"],
                         fixed=[100,0]),
                    dict(ref="R", group="right", box=[-200,-250,200,250], nets=["b"],
                         fixed=[8200,0]),
                    dict(ref=name, group="local", box=[-200,-300,800,300], nets=["a","b"],
                         region=[900,-1000,7300,1000])])
    points = {"L":[100,0], "R":[8200,0], name:[4000,0]}
    request = dict(pads={"L":[["A","a",100,0]], "R":[["B","b",-100,0]],
                         name:[["1","a",700,0],["2","b",-100,0]]},
                   moves=[dict(ref=name,angles=[0,180],travel_um=4000)],
                   links=[[name,"1","L","A",weight], [name,"2","R","B",2]])
    return spec, points, request


class Refinement(TestCase):
    def test_rotated_offsets_and_priorities(self):
        data = example()
        snapshot = deepcopy(data)
        r = refine(*data)
        self.assertEqual(data, snapshot)
        self.assertEqual(r["changed"], ["S"])
        self.assertEqual(r["rotations"]["S"], 180)
        self.assertEqual(r["boxes"]["S"], [900,-300,1900,300])
        self.assertEqual(r["points"]["S"], [1700,0])
        self.assertEqual(r["before"]["lengths_um"], [4500,4200])
        self.assertEqual(r["after"]["lengths_um"], [800,6300])
        self.assertEqual(r["after"]["weighted_um"], 16600)
        self.assertEqual(verify(*data, r["points"], r["rotations"]), r)
        self.assertEqual(r["status"], "review_required")
        self.assertFalse(r["release_allowed"])
        self.assertEqual(refine(*example("spare"))["after"], r["after"])
        self.assertEqual(refine(*example(weight=1))["points"]["S"], [7100,0])

    def test_keepout_grid_and_bounds(self):
        s, p, q = example()
        s["keepouts"] = [[900,-2600,2050,2600]]
        out = refine(s, p, q)
        self.assertEqual(out["boxes"]["S"][0], 2200)
        q["moves"][0]["travel_um"] = 145
        self.assertEqual(refine(s,p,q)["points"]["S"], [3900,0])
        q["moves"][0].update(angles=[0], travel_um=0)
        self.assertEqual(refine(s,p,q)["changed"], [])
        q["moves"][0].update(angles=[180,0])
        self.assertEqual(refine(s,p,q)["rotations"]["S"], 180)

    def test_stale_or_forbidden_edits(self):
        s, p, q = example()
        rotations = dict.fromkeys(p, 0)
        for changed, turns in [
                (dict(p, L=[200,0]), rotations), (p, dict(rotations,R=180)),
                (dict(p,S=[5500,0]), rotations), (p, dict(rotations,S=90)),
                (dict(p,S=[1700,0]), dict(rotations,S=True)), (dict(p,S=[501,0]), rotations),
                (dict(p,other=[1,0]), rotations), (p, {})]:
            with self.subTest(change=changed, turns=turns), self.assertRaises(ValueError):
                verify(s,p,q,changed,turns)
        s["parts"][2].pop("region")
        with self.assertRaisesRegex(ValueError, "间隙"):
            verify(s,p,q,dict(p,S=[900,0]),dict(rotations,S=180))
        q["moves"][0]["travel_um"] = 100
        with self.assertRaisesRegex(ValueError, "未授权"):
            verify(s,p,q,dict(p,S=[1700,0]),dict(rotations,S=180))

    def test_invalid_physical_evidence(self):
        s,p,q = example()
        for link in [["L","A","S","2",1], ["S","2","R","X",1],
                     ["L","A","S","1",True], ["L","A","S","1",0],
                     ["S","1","S","1",5]]:
            with self.subTest(link=link), self.assertRaises(ValueError):
                refine(s,p,dict(q,links=[link]))
        with self.assertRaises(ValueError):
            refine(s,p,dict(q,links=q["links"]+[["L","A","S","1",2]]))
        for changes in [dict(ref="L"),dict(ref="other"),dict(angles=[180]),dict(angles=[False]),
                        dict(angles=[0,90]),dict(travel_um=-1)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                refine(s,p,dict(q,moves=[dict(q["moves"][0],**changes)]))
        for invalid in [[["1","a",5000,0]], [], [["1","a",0,0],["1","b",0,0]],
                        [["1","a",0,0],["2","z",0,0]]]:
            with self.subTest(pads=invalid), self.assertRaises(ValueError):
                refine(s,p,dict(q,pads=dict(q["pads"],S=invalid)))
