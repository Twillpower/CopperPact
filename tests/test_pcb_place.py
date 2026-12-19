"""Independent geometry checks with a small unrelated board and injected faults."""
from copy import deepcopy
from random import Random
from unittest import TestCase

from copperpact.pcb_place import check, place


def item(ref, **changes):
    return dict(dict(ref=ref, box=[-200, -400, 800, 300], group="a", nets=["common"]), **changes)


def board(*parts):
    return dict(unit="um", board=[-2500, -3200, 11500, 7900], edge=300,
                gap=200, grid=100, keepouts=[], parts=list(parts))


class Placement(TestCase):
    def test_shifted_origin_and_lock(self):
        spec = board(item("A", fixed=[-1013, 210]), item("B", target=[4900, 550]),
                     item("C", region=[8600, -1700, 9600, -1000]))
        original = deepcopy(spec)
        out = place(spec)
        self.assertEqual(out, check(spec, out["points"]))
        self.assertEqual(spec, original)
        self.assertEqual(out["status"], "review_required")
        self.assertFalse(out["release_allowed"])
        self.assertEqual(out["points"]["A"], [-1013, 210])
        self.assertEqual(out["boxes"]["A"], [-1213, -190, -213, 510])
        self.assertEqual(out["points"]["C"], [8800, -1300])
        self.assertEqual(out["boxes"]["C"], [8600, -1700, 9600, -1000])
        changed = deepcopy(spec)
        for i, part in enumerate(changed["parts"]):
            part.update(ref=str(19-i), group="renamed", nets=["other"])
        renamed = place(changed)
        self.assertEqual(renamed["hpwl_um"], out["hpwl_um"])
        self.assertEqual(list(renamed["points"].values()), list(out["points"].values()))
        self.assertNotEqual(renamed["input_sha256"], out["input_sha256"])

    def test_nets_and_groups_guide_placement(self):
        spec = board(item("L", fixed=[-1300, 0], group="left", nets=["one"]),
                     item("R", fixed=[9600, 0], group="right", nets=["two"]),
                     item("A", nets=["one"]))
        last = spec["parts"][-1]
        left = place(spec)
        self.assertEqual(left["hpwl_um"], 900)
        self.assertLess(left["points"]["A"][0], 1000)
        last["nets"] = ["two"]
        self.assertGreater(place(spec)["points"]["A"][0], 8000)
        last.update(nets=[], group="left")
        self.assertLess(place(spec)["points"]["A"][0], 1000)
        last["group"] = "right"
        self.assertGreater(place(spec)["points"]["A"][0], 8000)

    def test_gap_limits_and_keepouts(self):
        spec = board(item("A", fixed=[0, 0]), item("B", fixed=[1200, 0]))
        spec["keepouts"] = [[2000, 500, 9000, 2000]]
        self.assertEqual(place(spec)["points"]["B"], [1200, 0])
        spec["parts"][1]["fixed"][0] = 1199
        with self.assertRaisesRegex(ValueError, "间隙"):
            place(spec)
        spec["parts"][1]["fixed"][0] = 1200
        spec["keepouts"][0][1] = 499
        with self.assertRaisesRegex(ValueError, "禁放"):
            place(spec)
        spec["keepouts"][0][1] = 500
        spec["parts"][1].pop("fixed")
        spec["keepouts"] += [[-2500, 500, 5500, 6000]]
        self.assertEqual(place(spec)["points"]["B"], [0, -900])

    def test_verify_coordinates_without_search(self):
        spec = board(item("A", fixed=[0, 0]), item("B"))
        ok = {"A":[0, 0], "B":[10400, 7300]}
        self.assertEqual(check(spec, ok)["hpwl_um"], 17700)
        for bad in [dict(A=[0, 0]), dict(ok, D=[100, 100]), dict(ok, B=[0, 0]),
                    dict(ok, A=[100, 0]), dict(ok, B=[10401, 7300]),
                    dict(ok, B=[10400, 7400]), dict(ok, B=[10500, 7300]),
                    dict(ok, B=[False, 7300]), dict(ok, B=[10400.0, 7300])]:
            with self.subTest(points=bad), self.assertRaises(ValueError):
                check(spec, bad)
        spec["parts"][1]["region"] = [-2500, -3200, 11000, 7900]
        with self.assertRaises(ValueError):
            check(spec, ok)

    def test_bad_inputs_and_unplaceable(self):
        for key, value in [("unit", "mil"), ("edge", -1), ("grid", False), ("grid", 0),
                           ("gap", 0), ("keepouts", [[0, 0, 2, 10000]]), ("board", [1, 1, 0, 3]),
                           ("parts", []), ("parts", [item("X"), item("X")]), ("side", "bottom")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                place(dict(board(item("X")), **{key:value}))
        for bad in [dict(box=[1, 2, 1, 4]), dict(nets=["M", "M"]), dict(group=""),
                    dict(target=[0, 0], fixed=[800, 300]), dict(target=[0, 9999]),
                    dict(region=[121, 230, 1121, 930]), dict(region=[1, 2, 3, 4])]:
            with self.subTest(changes=bad), self.assertRaises(ValueError):
                place(board(item("X", **bad)))
        with self.assertRaisesRegex(ValueError, "未找到"):
            place(dict(board(item("X")), keepouts=[[-2500, -3200, 11500, 7900]]))

    def test_single_movable_against_grid_enumeration(self):
        rng = Random(9)
        for _ in range(45):
            ranges = [[x, y, x+rng.randrange(350, 2100), y+rng.randrange(200, 1700)]
                      for x, y in [(rng.randrange(-1800, 2000), rng.randrange(-2200, 2000))
                                   for _ in range(6)]]
            spec = dict(board(item("P")), board=[-2500, -3200, 4200, 4900],
                        grid=500, keepouts=ranges)
            valid = []
            for x in range(-2000, 3100, 500):
                for y in range(-2500, 4301, 500):
                    if all(x+1000 <= a or x-400 >= c or y+500 <= b or y-600 >= d
                           for a,b,c,d in ranges):
                        valid.append([x, y])
            if valid:
                self.assertIn(place(spec)["points"]["P"], valid)
            else:
                with self.assertRaises(ValueError):
                    place(spec)
