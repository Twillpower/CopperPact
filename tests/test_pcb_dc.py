import unittest

from copperpact.pcb_dc import distribution, sense_envelope


class Distribution(unittest.TestCase):
    def test_single_supply(self):
        r = distribution("in", {"out": {"out": 3}}, {"in": 2}, {"out": 4})
        self.assertAlmostEqual(r["drop_mv"]["in"], 8)
        self.assertAlmostEqual(r["drop_mv"]["out"], 20)
        self.assertAlmostEqual(r["plane_mw"], 48)
        self.assertAlmostEqual(r["feed_mw"], 32)
        self.assertFalse(r["release_allowed"])

    def test_parallel_reference_change(self):
        # A and B each drive C through a 2 mOhm plane branch and a 1 mOhm lead.
        both = distribution("A", {"B": {"B": 4, "C": 2}, "C": {"B": 2, "C": 2}},
                            {"A": 1, "B": 1}, {"C": 2})
        self.assertAlmostEqual(both["peak_mv"], 3)
        for name in ("B", "second"):
            z = {"A": {"A": 2, name: 0}, name: {name: 2, "A": 0}}
            a = distribution("C", z, {name: 1, "A": 1}, {"C": 2})
            self.assertAlmostEqual(a["peak_mv"], both["peak_mv"])
            self.assertAlmostEqual(a["feed_a"][name], 1)
            b = distribution("C", z, {"A": 1}, {"C": 2})
            self.assertAlmostEqual(b["peak_mv"], 6)
            self.assertAlmostEqual(distribution("C", z, {"A": 1, name: 4}, {"C": 2})["peak_mv"], 4)

    def test_shared_path(self):
        z = {"p": {"p": 3, "q": 1}, "q": {"p": 1, "q": 5}}
        r = distribution("s", z, {"s": 2}, {"p": 3, "q": 1})
        self.assertAlmostEqual(r["peak_mv"], 18)
        self.assertAlmostEqual(r["drop_mv"]["q"], 16)

    def test_invalid(self):
        for z in (None, {}, {"a": {}}, {"a": {"a": True}}, {"a": {"a": float("nan")}},
                  {"a": {"a": 1, "b": 1}, "b": {"a": 0, "b": 1}},
                  {"a": {"a": 1, "b": 1}, "b": {"a": 1, "b": 1}}):
            with self.assertRaises(ValueError):
                distribution("s", z, {"s": 1}, {"a": 1})
        for feeds, loads in (({"s": 0}, {"a": 1}), ({"s": 1}, {"s": 2}),
                             ({"s": 1}, {"a": -1}), ({"s": 1}, {"missing": 1})):
            with self.assertRaises(ValueError):
                distribution("s", {"a": {"a": 2}}, feeds, loads)

    def test_sense_with_unloaded_ports(self):
        for name in ("tap", "other"):
            # Tap is one mOhm down the branch to A. B has an independent return.
            z = {"A": {"A": 3, "B": 0, name: 1}, "B": {"A": 0, "B": 2, name: 0},
                 name: {"A": 1, "B": 0, name: 1}}
            inputs = ("root", z, {"root": 2}, {"A": 3, "B": 1})
            case = sense_envelope(*inputs, name)
            self.assertAlmostEqual(case["nominal"]["min_mv"], -1)
            self.assertAlmostEqual(case["nominal"]["max_mv"], 6)
            self.assertAlmostEqual(case["corners"]["A"]["min_mv"], -4)
            self.assertAlmostEqual(case["maximum_mv"], 8)
            self.assertFalse(case["release_allowed"])
            for invalid in ("A", "root", "absent", None):
                with self.assertRaises(ValueError):
                    sense_envelope(*inputs, invalid)
