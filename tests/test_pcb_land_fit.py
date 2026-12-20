import unittest

from copperpact.pcb_land_fit import fit, notched_opening, paste_plan


class LandFit(unittest.TestCase):
    def setUp(self):
        self.a = dict(box=[500, 0, 900, 300], outward=[1, 0], heel=450, toe=800)
        self.b = dict(box=[0, 500, 300, 900], outward=[0, 1], heel=450, toe=800)
        self.c = dict(offset=20, heel=10, toe=70, limit=90, copper=160, web=100,
                      expansion=[30, 20, 40])

    def test_corner(self):
        r = fit({"a": self.a, "b": self.b}, self.c)
        self.assertEqual(r["extension"], 80)
        self.assertEqual(r["changes"]["b"], dict(box=[0, 420, 300, 900], expansion=20, heel=10, toe=80))
        self.assertFalse(r["release_allowed"])
        self.assertEqual(self.a["box"][0], 500)
        self.assertEqual(fit({"p": self.b, "y": self.a}, self.c)["changes"]["y"], r["changes"]["a"])

    def test_reversed(self):
        for n, box, end in [([-1, 0], [-900, 0, -500, 300], [-900, 0, -430, 300]),
                            ([0, -1], [0, -900, 300, -500], [0, -900, 300, -430])]:
            r = fit({"x": dict(self.a, outward=n, box=box)}, dict(self.c, offset=10))
            self.assertEqual(r["changes"]["x"]["box"], end)
            self.assertEqual(r["changes"]["x"]["expansion"], 40)

    def test_fail_closed(self):
        for spec in (dict(limit=79), dict(toe=81), dict(web=114), dict(copper=170)):
            self.assertEqual(fit({"a": self.a, "b": self.b}, dict(self.c, **spec))["changes"], {})
        for normal in (None, [True, 0], [0, 0], [1, -1]):
            with self.assertRaises(ValueError):
                fit({"a": dict(self.a, outward=normal)}, self.c)


class PastePlan(unittest.TestCase):
    def setUp(self):
        self.part = dict(previous=[-10, 0, 90, 30], box=[-20, 0, 90, 30],
                         safe=[-18, 1, 88, 29], openings=[[-18, 1, 88, 29]])
        self.f = dict(box=[-9, 0, 90, 30], locked=False)

    def test_registration(self):
        other = dict(previous=[0, 70, 90, 130], box=[0, 70, 90, 130],
                     safe=[0, 70, 90, 130], openings=[[0, 70, 35, 130], [45, 70, 90, 130]])
        inputs = {"tile": other, "x": self.part}
        fills = {"alpha": self.f, "beta": dict(self.f, box=other["previous"])}
        result = paste_plan(inputs, fills, 1, 10)
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["changes"]["beta"]["openings"], other["openings"])
        self.assertEqual(result["changes"]["alpha"]["land"], "x")
        self.assertFalse(paste_plan(inputs, fills, 1, 11)["changes"])
        self.assertEqual(paste_plan({"p": self.part}, {"y": self.f}, 1, 4)["changes"]["y"]["land"], "p")

    def test_protection(self):
        for group in ({}, {"k": dict(self.f, locked=True)}, {"k": self.f, "n": self.f},
                      {"k": dict(self.f, box=[0, 0, 90, 30])}):
            self.assertFalse(paste_plan({"p": self.part}, group, 1, 3)["changes"])
        for q in (dict(safe=[0, 0, 90, 30]), dict(box=[0, 30, 90, 60])):
            self.assertFalse(paste_plan({"p": dict(self.part, **q)}, {"f": self.f}, 1, 2)["changes"])
        with self.assertRaises(ValueError):
            paste_plan({"p": self.part}, {"f": dict(self.f, locked=0)}, 1, 3)
        with self.assertRaises(ValueError):
            paste_plan({"p": self.part}, {"f": self.f}, 1, True)


class NotchedOpening(unittest.TestCase):
    def plan(self, direction, **updates):
        spec = dict(reserve=20, area=244200, corner=30, minimum=80,
                    slot=120, tolerance=60, locked=False)
        spec.update(updates)
        box = [-70, 0, 570, 480] if direction[0] else [0, -70, 480, 570]
        return notched_opening(box, direction, **spec)

    def test_rotation_area_and_clearance(self):
        for normal in ([1, 0], [0, -1], [-1, 0], [0, 1]):
            case = self.plan(normal)
            self.assertFalse(case["release_allowed"])
            self.assertEqual(case["depth"], 150)
            path = case["path"]
            self.assertEqual(path[0], path[-1])
            self.assertEqual(len(set(map(tuple, path))), 12)
            self.assertEqual(sum(x*v-y*u for (x, y), (u, v) in zip(path, path[1:])), 488400)
            self.assertEqual([b-a for a, b in zip(path[7], path[8])], [150*t for t in normal])
            for axis, sign in enumerate(normal):
                values = [p[axis] for p in path]
                self.assertEqual((min(values), max(values)), (-50, 550) if sign else (20, 460))

    def test_rounding_and_limits(self):
        self.assertEqual(self.plan([1, 0], area=244140)["area"], 244080)
        self.assertEqual(self.plan([0, 1], slot=100)["depth"], 180)
        for update in (dict(locked=True), dict(tolerance=1, area=244140),
                       dict(slot=230), dict(minimum=121), dict(reserve=250), dict(area=1)):
            self.assertEqual(self.plan([1, 0], **update)["path"], [])
        for update in (dict(locked=0), dict(slot=True), dict(reserve=-2), dict(area=1.2)):
            with self.assertRaises(ValueError):
                self.plan([1, 0], **update)
        with self.assertRaises(ValueError):
            self.plan([1, 1])
