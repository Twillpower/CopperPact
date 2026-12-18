"""合成提案独立检查 P1 决策，测试不需要网络。"""

import unittest
from unittest.mock import patch

from copperpact.requirements import assess, decode


def point(v, a, peak=None):
    return {"voltage": v, "current": a, "max_voltage": peak}


def draft(*points, mode="continuous"):
    return {"mode": mode, "must": [], "preferences": [], "questions": [], "points": list(points)}


class RequirementsTests(unittest.TestCase):
    def test_ask_before_computing(self):
        cases = [
            ("24V 最大 3A", draft(point("24V", "3A"))),
            ("24V 持续 2A？", draft(mode="unclear")),
            ("24V 2A 脉冲恒流", draft(point("24V", "2A"))),
            ("持续 2A", draft(point(None, "2A"))),
            ("24V 持续 1A，最高 31V", draft(point("24V", "1A"))),
            ("24V 持续 1A", dict(draft(point("24V", "1A")), questions=["哪些必须锁定？"])),
        ]
        with patch("copperpact.requirements.check_power") as check:
            for text, proposal in cases:
                with self.subTest(text=text):
                    report = assess([text], proposal)
                    self.assertEqual(report["status"], "clarify")
                    self.assertTrue(report["questions"])
                    self.assertEqual(report["checks"], [])
            check.assert_not_called()

    def test_reply_and_multi_point(self):
        turns = ["5V、12V、24V，最大 3A，希望 180 元，电脑控制",
                 "各档持续 5V 3A、12V 2A、24V 1A。"]
        proposal = draft(point("5V", "3A"), point("12V", "2A"), point("24V", "1A"))
        proposal.update(must=["电脑控制"], preferences=["希望 180 元"])
        result = assess(turns, proposal)
        self.assertEqual(result["status"], "screened")
        self.assertEqual(result["turns"], turns)
        self.assertEqual(result["proposal"]["preferences"], ["希望 180 元"])
        self.assertEqual([c["points"][0]["power_uw"] for c in result["checks"]],
                         [15_000_000, 24_000_000, 24_000_000])

    def test_one_conflict_blocks_all(self):
        result = assess(["24V 持续 2A，5V 持续 1A"],
                        draft(point("24V", "2A"), point("5V", "1A")))
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["checks"][0]["points"][0]["margin_uw"], -18_000_000)
        self.assertEqual(result["checks"][1]["status"], "screened")

    def test_peak_and_chinese_units(self):
        result = assess(["24伏持续1250毫安，最高26.4伏"], draft(point("24V", "1250mA", "26.4V")))
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["checks"][0]["points"][1]["power_uw"], 33_000_000)

    def test_explicit_revision(self):
        turns = ["24V 持续 2A", "改为 24V 持续 1A，以此为准"]
        result = assess(turns, draft(point("24V", "1A")))
        self.assertEqual(result["status"], "screened")
        self.assertEqual(result["turns"][0], "24V 持续 2A")

    def test_swapped_currents_require_latest_pairs(self):
        turns = ["5V 持续 2A，24V 持续 1A", "改为 5V 持续 1A，24V 持续 2A，以此为准"]
        old = draft(point("5V", "2A"), point("24V", "1A"))
        new = draft(point("5V", "1A"), point("24V", "2A"))
        for proposal in (old, draft(*old["points"], *new["points"])):
            with patch("copperpact.requirements.check_power") as check:
                result = assess(turns, proposal)
                self.assertEqual(result["status"], "clarify")
                self.assertIn("配对", result["questions"][0])
                check.assert_not_called()
        actual = assess(turns, new)
        self.assertEqual(actual["status"], "rejected")
        self.assertEqual(actual["checks"][1]["points"][0]["margin_uw"], -18_000_000)

    def test_invalid_quantity(self):
        result = assess(["24V 持续 1.0001A"], draft(point("24V", "1.0001A")))
        self.assertEqual(result["status"], "invalid")

    def test_no_invented_values(self):
        for text in ("124V 持续 2A", "24V 持续 -2A", "24V 持续 1e2A", "24V 持续 2000mA"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                assess([text], draft(point("24V", "2A")))

    def test_invalid_shape(self):
        for proposal in (None, {}, dict(draft(), status="screened"), draft({}),
                         dict(draft(), must="USB"), draft(point(24, "2A")), draft(mode="pass")):
            with self.subTest(data=proposal), self.assertRaises(ValueError):
                assess(["24V 持续 2A"], proposal)
        for text in ('{"status":"x","status":"y"}', "[]", "not-json"):
            with self.assertRaises(ValueError):
                decode(text)
