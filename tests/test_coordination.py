import unittest
from unittest.mock import patch

from copperpact.coordination import envelope, propose
from copperpact.design import prepare
from copperpact.power import check_power
from tests.test_design import BENCH


def plan(mv, ma):
    return propose(check_power(f"{mv}mV", f"{ma}mA")["points"], envelope())


class CoordinationTests(unittest.TestCase):
    def test_original_and_proposed(self):
        draft = prepare(BENCH)
        groups = draft["coordination"]["groups"]
        self.assertEqual([g["proposed_ma"] for g in groups], [100, 500, 2600, 2000, 900])
        self.assertEqual([g["code"] for g in groups], [124, 620, 3227, 2482, 1117])
        self.assertEqual(groups[0]["ideal_ua"], 99902)
        self.assertEqual(groups[2]["requested_margin_ua"], -337000)
        self.assertEqual(groups[3]["requested_margin_ua"], 34000)
        self.assertEqual([p["voltage_mv"] for p in groups[4]["checks"]], [24000, 26400])
        self.assertEqual(draft["cases"][-1]["input"]["current_ma"], 1000)
        self.assertFalse(draft["release_allowed"])

    def test_edges(self):
        self.assertEqual(plan(24000, 1000)["status"], "candidate")
        self.assertEqual(plan(24499, 1000)["proposed_ma"], 1000)
        self.assertEqual(plan(24500, 1000)["proposed_ma"], 900)
        self.assertEqual(plan(28811, 800)["proposed_ma"], 800)
        self.assertIsNone(plan(28812, 800)["code"])
        self.assertIsNone(plan(30000, 1000)["code"])

    def test_trip_equality(self):
        # 1050 mA × 0.97 = 970 mA × 1.05
        self.assertEqual(plan(26400, 970)["proposed_ma"], 900)
        self.assertEqual(plan(26400, 969)["proposed_ma"], 969)

    def test_invalid_corner_or_thermal(self):
        for table in [(), ((9500, 2920),), ((9500, 2000), (9000, 1000)),
                      ((9500, 1000), (12000, 1100)), ((13500, 2200),)]:
            with patch("copperpact.coordination.TRIPS", table):
                self.assertIsNone(plan(5000, 500)["code"])
        with patch("copperpact.circuit.R_SA", 900):
            self.assertIsNone(plan(5000, 500)["code"])

    def test_sweep_each_millivolt(self):
        limits = envelope()
        self.assertEqual(max(r["late_power_pw"] for r in limits["bands"]), 29942100000000)
        for mv in range(3300, 30001):
            ma = min(3000, 30_000_000 // mv)
            group = propose([{"voltage_mv": mv, "current_ma": ma}], limits)
            if mv >= 28812:
                self.assertIsNone(group["code"])
                continue
            self.assertLessEqual(group["code"] * 3300, ma * 4096)
            self.assertLess(group["high_ua"], group["early_trip_ua"])
            self.assertLessEqual(mv * group["high_ua"], 30_000_000_000)
            self.assertLessEqual(group["checks"][0]["case_mc"], 75000)
