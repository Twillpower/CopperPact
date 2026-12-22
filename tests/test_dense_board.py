"""Small independent placement and route integration checks."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact import board_plan, dense_place, dense_route, pcb_place
from tests.test_board_plan import design, part
from tests.test_dense_route import slots


def strip(prefix="Z", net="run"):
    spec = design()
    spec["rules"].update(edge=300, gap=200, grid=50, step=100, dense=True)
    spec["board"] = [0, 0, 4000, 1400]
    spec["parts"] = []
    for i, size in enumerate((1600, 900, 500)):
        p = part(prefix+str(i), net, None, size=(300, 300))
        del p["fixed"]
        p.update(box=[-size//2, -400, size//2, 400])
        spec["parts"].append(p)
    return spec


class DenseBoard(TestCase):
    def test_exact_width_and_name_independence(self):
        for prefix, net in (("T", "S"), ("Q", "power")):
            spec = strip(prefix, net)
            spec["rules"]["dense"] = False
            with self.assertRaisesRegex(ValueError, "位置"):
                board_plan.plan(spec)
            spec["rules"]["dense"] = True
            before = deepcopy(spec)
            result = board_plan.plan(spec)
            self.assertEqual([p["at"] for p in result["parts"]], [[1100,700],[2550,700],[3450,700]])
            self.assertEqual(result["lines"], [[net,1,220,1100,700,3450,700]])
            self.assertTrue(board_plan.verify(spec, result))
            self.assertEqual(before, spec)
            spec["board"][2] -= 1
            with self.assertRaises(ValueError):
                board_plan.plan(spec)

    def test_rotation_off_origin_region_and_fixed(self):
        spec = strip()
        p, q, r = spec["parts"]
        p.update(box=[-400,-850,400,750], rotations=[0,90])
        q["region"] = [1900,300,3000,1100]
        r["fixed"] = [3450,700]
        layout = board_plan.plan(spec)
        self.assertEqual(layout["parts"][0]["rotation"], 90)
        self.assertEqual(layout["parts"][-1]["at"], [3450,700])
        self.assertTrue(board_plan.verify(spec, layout))
        spec["keepouts"] = [[2700,450,2800,500]]
        with self.assertRaises(ValueError):
            board_plan.plan(spec)

    def test_routing_retry_is_reached_through_public_plan(self):
        routing, rules = slots()
        spec = design()
        spec["rules"].update(rules, edge=300, gap=200, clearance=150, step=500)
        spec["keepouts"] = routing["keepouts"]
        spec["parts"] = [part(key, net, [x, y], size=(300,300))
                         for key, net, _, x, y, *_ in routing["pads"]]
        with self.assertRaisesRegex(ValueError, "未布通"):
            board_plan.plan(spec)
        spec["rules"]["dense"] = True
        result = board_plan.plan(spec)
        self.assertEqual(len(result["lines"]), 3)
        self.assertTrue(board_plan.verify(spec, result))
        result["lines"][0][2] -= 1
        with self.assertRaises(ValueError):
            board_plan.verify(spec, result)

    def test_switch_and_global_retry_budget(self):
        spec = design()
        spec["rules"]["dense"] = 1
        with self.assertRaisesRegex(ValueError, "布尔"):
            board_plan.plan(spec)
        spec["rules"]["dense"] = True
        with patch.object(dense_route, "route", side_effect=AssertionError("unused")):
            board_plan.plan(spec)
        for p in spec["parts"]:
            del p["fixed"]
        with patch.object(board_plan, "_route", side_effect=ValueError("test")), \
                patch.object(dense_route, "route", side_effect=ValueError("test")) as retry, \
                self.assertRaisesRegex(ValueError, "6 组"):
            board_plan.plan(spec)
        self.assertEqual(retry.call_count, 6)

    def test_alternatives_always_preserve_constraints(self):
        spec = strip()
        spec["board"][2] = 5400
        spec["parts"][0]["region"] = [400,0,3500,1400]
        spec["parts"][2]["fixed"] = [4500,700]
        spec["keepouts"] = [[4750,0,5000,100]]
        mechanical = board_plan._placement(spec)
        got = list(dense_place.alternatives(mechanical))
        self.assertGreater(len(got), 1)
        for layout in got:
            self.assertEqual(pcb_place.check(mechanical, layout["points"]), layout)
