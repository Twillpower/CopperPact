"""Layer, cutout and continuity examples independent of EDA files."""
from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_stack import check_stack


def hole(name, net, x, y):
    return dict(id=name, net=net, center=[x, y], kind="via", drill=200, diameter=500)


def board():
    layers = [dict(id=k, role=r, copper_nm=w) for k,r,w in [
        ("a","signal",30000), ("b","return",15000), ("c","power",15000), ("d","signal",30000)]]
    points = [[0,0],[10000,0],[10000,5000],[0,5000]]
    return dict(unit="um", board=[-500,-500,10500,5500], source="Synthetic geometry",
                layers=layers, dielectric_nm=[180000,1000000,180000],
                rules=dict(grid=50, edge=400, clearance=150, via_gap=200, pth_gap=300,
                           npth_gap=250, isolation=1000, neck=300),
                domains={"L":"common","R":"common","S":"common"}, keepouts=[],
                holes=[hole("L1","L",800,800), hole("L2","L",9200,800), hole("R1","R",5000,3500)],
                zones=[dict(id="ref",layer="b",net="L",points=points[:],contacts=["L1","L2"]),
                       dict(id="bus",layer="c",net="R",points=points[::-1],contacts=["R1"])],
                references=[dict(id="line", net="S", layer="a", start=[1000,2100],
                                 end=[9000,2100], width=200, zone="ref")])


class Stack(TestCase):
    def errors(self, spec):
        result = check_stack(spec)
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["status"], "rejected" if result["violations"] else "review_required")
        return {v["rule"] for v in result["violations"]}

    def test_orders_offsets_and_renaming(self):
        spec = board()
        prev = deepcopy(spec)
        self.assertFalse(self.errors(spec))
        self.assertEqual(prev,spec)
        spec["zones"][0]["id"] = "new"
        spec["references"][0]["zone"] = None
        self.assertEqual(check_stack(spec)["references"], {"line":"new"})
        spec["references"][0]["layer"] = "d"
        self.assertEqual(check_stack(spec)["references"], {"line":"bus"})

    def test_reference_wrong_layer_and_midpoint_void(self):
        spec = board()
        spec["references"][0]["zone"] = "bus"
        self.assertEqual(self.errors(spec), {"reference_gap"})
        spec["references"][0]["zone"] = "ref"
        spec["holes"][2]["center"] = [5000,2100]
        self.assertEqual(self.errors(spec), {"reference_gap"})
        spec["holes"][2]["center"] = [5000,2600]
        self.assertFalse(self.errors(spec))
        spec["references"][0]["width"] = 201
        self.assertEqual(self.errors(spec), {"reference_gap"})

    def test_cut_and_thin_neck(self):
        spec = board()
        spec["zones"][0]["points"] = [[0,0],[4500,0],[4500,2000],[5500,2000],[5500,0],
                                        [10000,0],[10000,5000],[5500,5000],[5500,2200],
                                        [4500,2200],[4500,5000],[0,5000]]
        self.assertEqual(self.errors(spec), {"neck"})
        spec["holes"].append(hole("obstacle","S",5100,2100))
        result = check_stack(spec)
        self.assertEqual(result["zones"]["ref"]["components"],2)
        self.assertIn("fragmented", self.errors(spec))

    def test_ground_cut_by_adjacent_antipads(self):
        spec = board()
        for i in range(7):
            spec["holes"].append(hole(str(i),"S",3800,300+750*i))
        self.assertIn("fragmented", self.errors(spec))
        self.assertIn("reference_gap", self.errors(spec))

    def test_cross_domain_and_keepout(self):
        spec = board()
        spec["domains"]["R"]="different"
        spec["keepouts"] = [[200,100,500,1300]]
        self.assertTrue({"isolation","hole_isolation","keepout"} <= self.errors(spec))
        spec = board()
        spec["zones"][1]["layer"]="b"
        self.assertTrue({"zone_gap","empty_layer"} <= self.errors(spec))

    def test_invalid_contract(self):
        for mutate in [
            lambda s: s["rules"].update(grid=0),
            lambda s: s["rules"].update(clearance=False),
            lambda s: s["dielectric_nm"].pop(),
            lambda s: s["layers"][1].update(copper_nm=0),
            lambda s: s["zones"][0].update(contacts=["R1"]),
            lambda s: s["holes"][0].update(kind="blind"),
            lambda s: s["zones"][0].update(points=[[500,500],[9000,500],[200,2000],[100,500]]),
            lambda s: s["zones"][0].update(points=[[0,0],[8000,0],[8000,2000],
                [4000,2000],[4000,-100],[0,-100]]),
        ]:
            with self.subTest(case=mutate), self.assertRaises(ValueError):
                spec = board()
                mutate(spec)
                check_stack(spec)

    def test_missing_contact_and_cutout(self):
        spec = board()
        spec["holes"][1]["center"] = [10200,4500]
        self.assertEqual(self.errors(spec), {"contact", "edge"})
        spec["holes"].append(dict(id="cut",kind="npth",net=None,drill=600,
                                  diameter=600,center=[5200,2200]))
        self.assertTrue({"contact","reference_gap"} <= self.errors(spec))

    def test_plated_hole_tangent_to_keepout(self):
        spec = board()
        spec["board"][2] = 12500
        spec["keepouts"] = [[11500,100,12000,5000]]
        spec["holes"].append(hole("x","S",11250,2100))
        self.assertEqual(self.errors(spec), {"keepout"})
        spec["holes"][-1]["center"][0] -= 1
        self.assertFalse(self.errors(spec))

    def test_stack_readback_and_quantization(self):
        spec = board()
        self.assertEqual(check_stack(spec)["physical_stack"],"unverified")
        spec["observed"] = dict(layer_ids=list("abcd"), copper_nm=[30002,15000,15000,30000],
                                dielectric_nm=[180000,1000000,180002], tolerance_nm=2)
        self.assertEqual(check_stack(spec)["physical_stack"],"matched")
        spec["observed"]["tolerance_nm"] = 1
        self.assertEqual(self.errors(spec), {"dielectric_nm","copper_nm"})
        self.assertEqual(check_stack(spec)["physical_stack"],"mismatch")
        spec["observed"]["layer_ids"] = list("acbd")
        self.assertEqual(self.errors(spec), {"layer_order"})
        spec["observed"]["tolerance_nm"] = 15000
        with self.assertRaises(ValueError):
            check_stack(spec)
