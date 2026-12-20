"""Independent distances and failure cases for the copper review."""
from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_rules import check_rules


def board():
    minimums = dict(width=100, clearance=120, edge=300, smd_size=200, smd_gap=170,
                    via_drill=180, via_ring=90, pth_drill=400, pth_ring=180,
                    via_track=250, pth_track=350, via_pad=140, via_gap=220,
                    hole_gap=400, npth_drill=450, npth_gap=300, isolation=1400)
    pads = [
        dict(id="P", net="A", domain="left", layer="front", box=[100, 100, 600, 400], drill=0),
        dict(id="Q", net="B", domain="left", layer="*", box=[1000, 100, 2000, 1100], drill=600),
        dict(id="R", net="C", domain="right", layer="front", box=[7000, 0, 7600, 600], drill=0),
    ]
    return dict(unit="um", board=[-1000, -1000, 10000, 8000], layers=["front", "back"],
                source="Synthetic two-layer process", minimums=minimums,
                rules=dict(minimums, width=140, isolation=1500), background="left",
                zones={"right": [6000, -1000, 10000, 8000]}, keepouts=[[4500, -1000, 6000, 6000]],
                nets={"A": "left", "B": "left", "C": "right"}, pads=pads, lines=[],
                vias=[], copper=[], holes=[])


def line(a, b, net="A", layer="front", name="wire", width=200):
    return dict(id=name, start=a, end=b, width=width, net=net, layer=layer)


def via(x, y, name="v"):
    return dict(id=name, center=[x, y], diameter=400, drill=200, net="A")


class CopperRules(TestCase):
    def test_rounded_openings(self):
        spec = board()
        spec["pads"].append(dict(spec["pads"][0], id="S", box=[750, 550, 950, 800]))
        spec["mask"] = dict(source="profile", expansion=50, min_web=100, min_track=100)
        self.assertIn("mask_web", self.violations(spec))
        spec["mask"]["radii"] = {"S": 50, "P": 50}
        self.assertNotIn("mask_web", self.violations(spec))
        spec["pads"][-1]["box"] = [750, 100, 950, 400]
        self.assertIn("mask_web", self.violations(spec))
        for radii in ({"P": 51}, {"Q": 20}, {"S": -1}, {"T": 20}, {"S": True}, None):
            spec["mask"]["radii"] = radii
            with self.assertRaises(ValueError):
                check_rules(spec)

    def violations(self, spec):
        result = check_rules(spec)
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["status"], "rejected" if result["violations"] else "review_required")
        return {v["rule"] for v in result["violations"]}

    def test_valid_renamed_and_shifted(self):
        spec = board()
        spec["lines"] = [line([200, 300], [200, 3600])]
        spec["vias"] = [via(200, 3600)]
        before = deepcopy(spec)
        self.assertFalse(self.violations(spec))
        self.assertEqual(before, spec)
        spec["nets"]["different"] = spec["nets"].pop("A")
        for table in ("pads", "lines", "vias"):
            spec[table][0]["net"] = "different"
        spec["rules"]["via_ring"] = 100
        self.assertFalse(self.violations(spec))
        self.assertNotEqual(check_rules(before)["source_sha256"], check_rules(spec)["source_sha256"])

    def test_invalid_configuration(self):
        for field in board()["rules"]:
            spec = board()
            spec["minimums"][field] = spec["rules"][field] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_rules(spec)
        for mutate in [
            lambda s: s.update(unit="mm"),
            lambda s: s["rules"].update(width=99),
            lambda s: s.update(keepouts=[]),
            lambda s: s.update(layers=["front", "front"]),
            lambda s: s["zones"].update(other=[5000, 500, 7000, 3000]),
            lambda s: s["pads"][0].update(domain="right"),
            lambda s: s["pads"][0].update(net="undeclared"),
            lambda s: s["pads"][1].update(layer="back"),
            lambda s: s["pads"][0].update(layer="unknown"),
            lambda s: s["pads"][0].update(id="R"),
            lambda s: s["pads"][0].update(drill=False),
            lambda s: s["lines"].append(line([0, 0], [0, 0])),
            lambda s: s["vias"].append(dict(via(100, 200), drill=0)),
            lambda s: s["rules"].update(edge=300.0),
        ]:
            with self.subTest(mutation=mutate), self.assertRaises(ValueError):
                spec = board()
                mutate(spec)
                check_rules(spec)

    def test_keepout_and_terminal_bypass(self):
        spec = board()
        spec["layers"].insert(1, "inner")
        spec["lines"] = [line([1000, 2700], [8000, 3500], layer="inner")]
        self.assertEqual(self.violations(spec), {"keepout", "foreign_domain"})
        spec["lines"] = [line([7400, 7000], [4000, 7000], net="C", layer="back")]
        self.assertEqual(self.violations(spec), {"outside_domain"})
        spec["lines"] = [line([100, 2700], [4400, 2700])]
        self.assertEqual(self.violations(spec), {"keepout"})  # Round end just touches.
        spec["lines"][0]["end"][0] -= 1
        self.assertFalse(self.violations(spec))

    def test_areas_vias_and_cross_layer_isolation(self):
        spec = board()
        spec["copper"] = [dict(id="plane", layer="back", box=[3000, 400, 5950, 800], net="B")]
        self.assertEqual(self.violations(spec), {"isolation", "keepout"})
        spec["copper"].clear()
        spec["vias"] = [via(4450, 3500)]
        self.assertEqual(self.violations(spec), {"keepout"})
        spec["pads"][0]["box"] = [4300, 200, 4700, 500]
        self.assertEqual(sum(v["rule"] == "keepout" for v in check_rules(spec)["violations"]), 2)

    def test_layer_intersections(self):
        spec = board()
        spec["lines"] = [line([0, 2000], [4000, 6000]), line([0, 6000], [4000, 2000], "B", "back", "b")]
        self.assertFalse(self.violations(spec))
        spec["lines"][1]["layer"] = "front"
        self.assertEqual(self.violations(spec), {"clearance"})
        spec["lines"][1].update(start=[400, 2400], end=[800, 2800])
        self.assertEqual(self.violations(spec), {"clearance"})
        spec["lines"][1]["layer"] = "back"
        spec["vias"] = [via(600, 2600)]
        self.assertEqual(self.violations(spec), {"clearance", "via_track"})

    def test_exact_round_corners_and_width(self):
        spec = board()
        spec["rules"]["clearance"] = 150
        # Endpoint-to-pad corner has 150:200:250 triangle, leaving 150 after half width.
        spec["lines"] = [line([-400, -500], [-50, -100], net="B")]
        self.assertFalse(self.violations(spec))
        spec["lines"][0]["end"][0] += 1
        self.assertEqual(self.violations(spec), {"clearance"})
        spec["lines"] = [line([0, 2200], [3000, 2200], width=139)]
        self.assertEqual(self.violations(spec), {"width"})

    def test_through_hole_ring_track_and_via_in_pad(self):
        spec = board()
        spec["lines"] = [line([0, 1350], [3500, 1350], layer="back")]
        self.assertFalse(self.violations(spec))  # 750 - 300 - 100 = 350.
        spec["lines"][0].update(start=[0, 1349], end=[3500, 1349])
        self.assertEqual(self.violations(spec), {"pth_track"})
        spec["pads"][1]["drill"] += 50
        self.assertIn("pth_ring", self.violations(spec))
        spec["vias"] = [via(300, 320)]
        self.assertIn("via_pad", self.violations(spec))
        spec["vias"][0].update(drill=160, diameter=300)
        self.assertTrue({"via_drill", "via_ring"} <= self.violations(spec))

    def test_hole_spacing_even_same_net(self):
        spec = board()
        spec["vias"] = [via(3000, 2000), via(3000, 2419, "v2")]
        self.assertEqual(self.violations(spec), {"via_gap"})
        spec["holes"] = [dict(id="cut", center=[3000, 3000], drill=500)]
        self.assertEqual(self.violations(spec), {"via_gap", "hole_gap", "npth_gap"})
        spec["holes"][0].update(center=[-500, 3000], drill=550)
        self.assertEqual(self.violations(spec), {"via_gap", "edge"})

    def test_independent_unconnected_pads(self):
        spec = board()
        spec["pads"].extend([dict(spec["pads"][0], id="n1", net=None, box=[0, 2500, 300, 2700]),
                             dict(spec["pads"][0], id="n2", net=None, box=[450, 2500, 630, 2700])])
        self.assertEqual(self.violations(spec), {"smd_gap", "smd_size"})

    def test_opening_expansion_and_same_net_web(self):
        s = board()
        s["pads"].append(dict(s["pads"][0], id="next", box=[750, 100, 950, 400]))
        s["mask"] = dict(source="mask trial", expansion=25, min_web=100, min_track=90)
        self.assertNotIn("mask_web", self.violations(s))
        self.assertEqual(check_rules(s)["mask"]["at_or_below_limit"]["mask_web"]["actual"], 100)
        s["mask"]["expansion"] = 26
        self.assertIn("mask_web", self.violations(s))
        s["pads"][-1]["layer"] = "back"
        self.assertNotIn("mask_web", self.violations(s))
        s["mask"]["expansion"] = -1
        with self.assertRaises(ValueError):
            check_rules(s)

    def test_mask_to_adjacent_trace(self):
        s = board()
        s.update(mask=dict(source="process", expansion=40, min_web=110, min_track=100),
                 lines=[line([100, 630], [600, 630], net="B")])
        self.assertEqual(self.violations(s), {"mask_track"})
        s["mask"]["expansion"] = 0
        self.assertFalse(self.violations(s))
        s["mask"]["expansion"] = 40
        s["lines"][0]["net"] = "A"
        self.assertFalse(self.violations(s))
        s["layers"].insert(1, "core")
        s["pads"][0]["layer"] = "core"
        with self.assertRaises(ValueError):
            check_rules(s)

    def test_local_mask_overrides(self):
        s = board()
        s["pads"][1]["box"] = [2000, 100, 3000, 1100]
        s["pads"].append(dict(s["pads"][0], id="other", box=[750, 100, 950, 400]))
        s["mask"] = dict(source="custom", expansion=40, overrides={"P": 10},
                         min_web=100, min_track=90)
        self.assertFalse(self.violations(s))
        s["mask"]["overrides"]["P"] = 11
        self.assertEqual(self.violations(s), {"mask_web"})
        for value in ({"unknown": 10}, {"Q": 10}, {"P": True}, [], None):
            s["mask"]["overrides"] = value
            with self.assertRaises(ValueError):
                check_rules(s)
