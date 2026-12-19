"""A serial plan must preserve units, forbidden shared grounds and control polarity.

Equivalent rates select the same circuit. Malformed rates, a missing isolated
domain or a request for inverted direction must never produce a circuit.
"""
import unittest

from copperpact.intent import analyze, request
from copperpact.planning import plan
from tests.test_planning import UART, data


def serial(rate, extra=""):
    return plan(data(UART.replace("115.2 kbps", rate) + extra))


class SignalConstraintTests(unittest.TestCase):
    def test_complete_rate_and_selection(self):
        for text, expected in (("波特率 1 Mbps", 1000000), ("波特率 1.625 Mbps", 1625000),
                               ("波特率为 900 kbit/s", 900000), ("波特率：500.001 kbaud", 500001),
                               ("波特率 500000", 500000), ("波特率=9600", 9600)):
            with self.subTest(text=text):
                reported = serial(text)
                self.assertEqual(reported["parameters"]["rate_bps"], expected)
                self.assertEqual(reported["selected"], serial(f"{expected} bps")["selected"])
                facts = [f["quote"] for f in reported["facts"] if f["kind"] == "rate"]
                self.assertEqual(facts, [text])
        self.assertNotEqual(serial("波特率 500 kbps")["selected"], serial("波特率 501 kbps")["selected"])
        self.assertIsNone(serial("波特率 2 Gbps")["circuit"])

    def test_incomplete_or_invalid_rate_never_uses_a_numeric_fragment(self):
        for text in ("-200 kbps", "波特率 − 200 kbps", "波特率 1.5", "波特率 1.2.3 Mbps",
                     "波特率 2 MB/s", "波特率 2 MbpsExtra", "波特率 1e6 bps", "波特率 0 bps",
                     "0.00001 kbps", "115,200 bps", "波特率 115,200", "1 Mbps，9600 bps"):
            with self.subTest(text=text):
                self.assertIsNone(serial(text)["circuit"])

    def test_forbidden_ground_is_not_a_positive_ground_fact(self):
        for text in ("严禁共地", "不要共地", "不可共地", "禁止输入输出直接共地",
                     "不允许两侧直接共地", "两侧不能共用地线"):
            with self.subTest(text=text):
                result = serial("9600 bps", "，" + text)
                self.assertIsNone(result["circuit"])
                self.assertIn("isolated_power", result["gaps"])
                self.assertEqual([f["value"] for f in result["facts"] if f["kind"] == "ground"], [False])
                self.assertFalse(analyze(request(["要求隔离，" + text]))["conflicts"])
        self.assertIsNotNone(serial("9600 bps", "，两侧直接共地")["circuit"])

    def test_incompatible_direction_polarity(self):
        for text in ("发送使能低电平有效", "方向引脚低有效", "DE 低有效", "低电平发送，高电平接收",
                     "方向控制信号为低电平有效", "高电平时接收", "发送时拉低", "DE active low",
                     "接收使能高电平有效", "低电平使能发送", "RE# active high"):
            with self.subTest(text=text):
                result = serial("9600 bps", "，" + text)
                self.assertIsNone(result["circuit"])
                self.assertIn("unsupported_direction_polarity", result["gaps"])
        for text in ("DE 高有效，接收使能低有效", "方向高电平发送，低电平接收", "发送时拉高"):
            with self.subTest(text=text):
                self.assertIsNotNone(serial("9600 bps", "，" + text)["circuit"])
