"""按数据手册引脚角色、手算电阻比和分量价格校核候选表。"""

import unittest
from fractions import Fraction

from copperpact.circuit import assumptions
from copperpact.parts import candidates, cost, topology


class PartsTests(unittest.TestCase):
    def test_parts_and_quantities(self):
        parts = candidates()
        refs = [ref for part in parts for ref in part["refs"]]
        self.assertCountEqual(refs, ["U1", "U2", "U3", "Q1", "R9"])
        for part in parts:
            self.assertTrue(part["source"].startswith("https://"))
            if part["unit_usd"] is not None:
                self.assertGreaterEqual(part["order_qty"], len(part["refs"]))

    def test_cost_not_final(self):
        report = cost(candidates())
        # 新分流器不复用旧料报价，只保留主控和两片运放。
        self.assertEqual(report["known_board_cny"], "46.2833")
        self.assertEqual(report["known_first_order_cny"], "46.2833")
        self.assertEqual(report["remaining_after_reserves_cny"], "38.71")
        self.assertIn("R9", report["unquoted"])
        self.assertIn("Q1", report["unquoted"])
        self.assertIn("protection", report["unquoted"])
        self.assertIsNone(report["total_cny"])
        self.assertIsNone(report["within_budget"])

    def test_missing_price(self):
        parts = candidates()
        parts[1]["unit_usd"] = None
        self.assertIn("U2", cost(parts)["unquoted"])
        self.assertIsNone(cost(parts)["total_cny"])

    def test_feedback_and_supplies(self):
        pins = topology()["pin_intent"]
        for ref, supply in (("U1", "AUX_12V"), ("U2", "AUX_5V")):
            self.assertCountEqual(pins[ref], "12345678")
            self.assertEqual(pins[ref]["8"], supply)
            self.assertEqual(pins[ref]["4"], "AGND")
            self.assertEqual(pins[ref]["1"], pins[ref]["2"])
        self.assertEqual([pins["U1"][i] for i in "567"], ["I_SET", "FB_NEG", "GATE_DRIVE"])
        self.assertEqual([pins["U2"][i] for i in "567"], ["SH_HI", "I_FB", "I_BUF"])

    def test_ratios_and_resources(self):
        plan = topology()
        ohms = {(a, b): r for a, b, r in plan["resistors_ohm"]}
        for a, b, name in [("DAC_BUF", "I_SET", "set_divisor"), ("DUT_POS", "V_DIV", "voltage_divisor"),
                           ("I_BUF", "I_FB", "current_gain")]:
            ratio = 1 + Fraction(ohms[a, b], ohms[b, "AGND"])
            self.assertEqual(ratio, assumptions()[name])
        self.assertEqual(plan["resources"]["raw_bytes"], 16000)
        self.assertEqual(plan["protection_candidate"]["min_comparator_channels"], 12)
        self.assertEqual(plan["excluded_q1"]["mpn"], "NCEA09N70A")
        self.assertEqual(next(p["mpn"] for p in candidates() if "Q1" in p["refs"]), "IXTH75N10L2")
