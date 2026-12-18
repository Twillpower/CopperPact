"""独立预期见 docs/t15.md。只导入公共入口，避免与实现共享阈值。"""

import unittest

from copperpact.power import check_power


class PowerTests(unittest.TestCase):
    def test_t15(self):
        report = check_power("24V", "2A")
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["issues"], ["nominal_power"])
        self.assertEqual(report["points"], [
            dict(kind="nominal", voltage_mv=24000, current_ma=2000,
                 power_uw=48_000_000, margin_uw=-18_000_000)
        ])
        self.assertEqual(report["ceiling_ma"], 1250)
        for text in ("48 W", "30 W", "超出 18 W", "拒绝", "保留原始要求"):
            self.assertIn(text, report["message"])

    def test_control_and_boundaries(self):
        for v, a, power, margin, limit in [
            ("24 V", "1 A", 24_000_000, 6_000_000, 1250),
            ("24000mV", "1250 mA", 30_000_000, 0, 1250),
            ("3.3V", "0.1A", 330_000, 29_670_000, 3000),
            ("30V", "1A", 30_000_000, 0, 1000),
            ("10V", "3A", 30_000_000, 0, 3000),
        ]:
            with self.subTest(v=v, a=a):
                report = check_power(v, a)
                self.assertEqual(report["status"], "screened")
                self.assertEqual(report["issues"], [])
                self.assertEqual(report["ceiling_ma"], limit)
                point, = report["points"]
                self.assertEqual((point["power_uw"], point["margin_uw"]), (power, margin))
                self.assertIn("不授权上电", report["message"])
                if not margin:
                    self.assertIn("余量 0 W", report["message"])

    def test_peak(self):
        for a, status, uw in [
            ("1.25A", "rejected", 33_000_000),
            ("1136mA", "screened", 29_990_400),
            ("1137mA", "rejected", 30_016_800),
        ]:
            with self.subTest(a=a):
                report = check_power("24V", a, "26.4V")
                nominal, peak = report["points"]
                self.assertEqual(report["status"], status)
                self.assertEqual(report["ceiling_ma"], 1136)
                self.assertGreaterEqual(nominal["margin_uw"], 0)
                self.assertEqual(peak["power_uw"], uw)
                if status == "rejected":
                    self.assertEqual(report["issues"], ["maximum_power"])

    def test_small_excess(self):
        result = check_power("12V", "2.501A")
        self.assertEqual(result["status"], "rejected")
        self.assertIn("超出 0.012 W", result["message"])

    def test_independent_limits(self):
        for v, a, high, issues in [
            ("5V", "5A", None, ["current_range"]),
            ("5V", "0mA", None, ["current_range"]),
            ("5V", "99mA", None, ["current_range"]),
            ("0V", "1A", None, ["nominal_voltage_range"]),
            ("3299mV", "1A", None, ["nominal_voltage_range"]),
            ("24V", "100mA", "30001mV", ["maximum_voltage_range"]),
            ("31V", "4A", None, ["current_range", "nominal_voltage_range", "nominal_power"]),
        ]:
            with self.subTest(v=v, a=a, high=high):
                result = check_power(v, a, high)
                self.assertEqual(result["status"], "rejected")
                self.assertCountEqual(result["issues"], issues)
                if any("voltage" in code for code in issues):
                    self.assertIsNone(result["ceiling_ma"])

    def test_missing(self):
        for v, a, issues in [
            (None, None, ["missing_voltage", "missing_current"]),
            (None, "1A", ["missing_voltage"]),
            ("24V", None, ["missing_current"]),
        ]:
            with self.subTest(v=v, a=a):
                report = check_power(v, a, "26V")
                self.assertEqual(report["status"], "clarify")
                self.assertEqual(report["issues"], issues)
                self.assertEqual(report["points"], [])
                self.assertIsNone(report["ceiling_ma"])

    def test_invalid_before_missing(self):
        for raw in ("", "24", "24v", "24A", "24.0001V", "5.0mV", "-1V", "1e2V",
                    "NaNV", "１２V", "1" * 10000 + "V", 24, True):
            with self.subTest(value=str(raw)[:15]):
                result = check_power(raw, None)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["issues"], ["invalid_voltage"])
                self.assertEqual(result["points"], [])
                self.assertIsNone(result["ceiling_ma"])
        self.assertEqual(check_power("5V", "1V")["issues"], ["invalid_current"])
        self.assertEqual(check_power("5V", "1A", "")["issues"], ["invalid_max_voltage"])
        self.assertEqual(check_power("24V", "1A", "23V")["issues"], ["max_below_nominal"])

    def test_all_integer_voltage_limits(self):
        # 只用不等式独立证明所报上限可达且再加 1 mA 越界，不重用除法实现。
        for mv in range(3300, 30001):
            v = f"{mv}mV"
            limit = check_power(v, "100mA")["ceiling_ma"]
            self.assertTrue(100 <= limit <= 3000 and mv * limit <= 30_000_000, v)
            self.assertTrue(limit == 3000 or mv * (limit + 1) > 30_000_000, v)
            self.assertEqual(check_power(v, f"{limit}mA")["status"], "screened", v)
            self.assertEqual(check_power(v, f"{limit + 1}mA")["status"], "rejected", v)
