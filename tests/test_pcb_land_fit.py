import unittest

from copperpact.pcb_land_fit import fit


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
