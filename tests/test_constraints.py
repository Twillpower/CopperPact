import unittest

from copperpact.constraints import evaluate, milli, power_check


class ConstraintTests(unittest.TestCase):
    def test_exact_units(self):
        for raw, value in (("24V", 24000), ("12.345 V", 12345), ("5毫伏", 5)):
            self.assertEqual(milli(raw, "V"), value)
        for raw in ["-1V", "5A", "1e3V", "0V", "1.1234V", "0.1mV", "5V垃圾"]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                milli(raw, "V")

    def test_exact_power(self):
        for current, margin in [("1A", 6), ("1.25A", 0), ("2A", -18)]:
            r = power_check("24V", current, "30W")
            self.assertEqual(r["margin_uw"], margin * 10**6)
        self.assertEqual(power_check("3mV", "334mA", "1mW")["margin_uw"], -2)

    def test_different_limits(self):
        r = evaluate(["器件额定功率 30 W，持续吸收功率不得超过 20W，24V 持续 1A"])
        self.assertEqual([c["origin"] for c in r["limits"]], ["device", "user"])
        self.assertEqual([c["margin_uw"] for c in r["checks"]], [6000000, -4000000])
        self.assertTrue(r["violations"])

    def test_budget_does_not_replace_pairs(self):
        r = evaluate(["保持 30W 功率级，5V 持续 1A，24V 持续 2A", "预算 180 元"])
        self.assertEqual([p["power_uw"] for p in r["checks"]], [5000000, 48000000])
        self.assertEqual(r["checks"][1]["margin_uw"], -18000000)
        self.assertEqual(r["points"][1]["source_turn"], 1)

    def test_max_belongs_to_first(self):
        r = evaluate(["功率上限 30W，第一档 12V 持续 2A，最高 16V。第二档 15V 持续 1A。"])
        self.assertEqual([c["power_uw"] for c in r["checks"]], [24000000, 32000000, 15000000])
        self.assertEqual(r["checks"][1]["point_id"], r["points"][0]["id"])
        self.assertTrue(r["violations"])

    def test_input_and_output(self):
        r = evaluate(["24 V 输入，5 V 输出，持续供电 2 A 的降压板"])
        self.assertEqual([p["role"] for p in r["points"]], ["input", "output"])
        self.assertIsNone(r["points"][0]["ma"])
        self.assertEqual([c["power_uw"] for c in r["checks"]], [10000000])
        self.assertEqual(r["limits"], [])

    def test_ambiguous_or_missing(self):
        for text in ["24V 持续 1A", "5V、12V、24V 最大 3A", "24V 2A 脉冲",
                     "功率上限 30W，24V 持续 2A，最高 20V", "24V 输入，输出 2A",
                     "功率上限 30W，24V 持续 -2A", "功率上限 30W，24V 持续 2A，另有 50V"]:
            with self.subTest(text=text):
                self.assertTrue(evaluate([text])["questions"])

    def test_revision(self):
        r = evaluate(["负载限制 30W，24V 持续 2A", "改为 24V 持续 1A，以此为准"])
        self.assertEqual(r["points"][1]["replaces"], [r["points"][0]["id"]])
        self.assertEqual([c["power_uw"] for c in r["checks"]], [24000000])
        self.assertFalse(r["violations"])

    def test_standalone_limit_revision(self):
        r = evaluate(["功率上限 30W，24V 持续 1A", "功率上限改为 20W"])
        self.assertEqual(r["limits"][1]["replaces"], [r["limits"][0]["id"]])
        self.assertEqual(r["checks"][0]["margin_uw"], -4000000)

    def test_no_role_inference_across_ports(self):
        r = evaluate(["输入电源为 24V，给外设持续供电 2A"])
        self.assertFalse(r["checks"])
        self.assertTrue(r["questions"])

    def test_power_limit_on_output(self):
        r = evaluate(["输入24V，5V输出持续供电2A，输出功率不得超过8W"])
        self.assertEqual(r["violations"][0]["margin_uw"], -2000000)
        self.assertEqual(r["limits"][0]["role"], "output")
        r = evaluate(["输入24V持续1A，输出5V持续2A，功率上限20W"])
        self.assertTrue(r["questions"])
        self.assertTrue(all(row["limit_id"] is None for row in r["checks"]))

    def test_relisting_resolves_old_missing_values(self):
        r = evaluate(["5V、12V、24V，最大 3A", "各档持续 5V 3A、12V 2A、24V 1A。功率上限30W，以此为准"])
        self.assertEqual(r["questions"], [])
        self.assertEqual(len(r["checks"]), 3)

    def test_peak_without_assignment(self):
        r = evaluate(["功率上限 30W，5V 持续 2A，24V 持续 1A。第一档最高 16V"])
        self.assertTrue(r["questions"])
        self.assertTrue(all(row["max_mv"] is None for row in r["points"]))

    def test_unrelated_revision_does_not_override_limit(self):
        r = evaluate(["用户限制20W，24V持续1A", "预算改为150元，器件额定功率30W"])
        self.assertEqual(len(r["violations"]), 1)
        self.assertEqual(r["violations"][0]["margin_uw"], -4000000)
