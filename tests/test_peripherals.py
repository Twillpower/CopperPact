"""Compound requests must not silently degrade to a single supported path."""
import unittest
from copperpact.intent import analyze, request
from copperpact.planning import plan
from tests.test_planning import UART, data


class PeripheralTests(unittest.TestCase):
    def test_sampling_is_not_a_supply_and_does_not_hide_an_actual_overload(self):
        for digits, signal, expected in [("四", "0–5 V", [0,5000]), ("3", "-1.5~+2V", [-1500,2000]),
                                         ("12", "0.2 V 至 1.8 V", [200,1800])]:
            with self.subTest(signal=signal):
                words = [f"{digits}路 {signal} 采样", "电子负载持续吸收 12 V 2 A，功率上限 20 W"]
                intent = analyze(request(words))
                fact, = [f for f in intent["facts"] if f["kind"]=="analog_range"]
                self.assertEqual(fact["mv"],expected)
                self.assertEqual(fact["quote"], signal)
                self.assertEqual(fact["source_turn"],1)
                self.assertEqual(intent["status"], "rejected")
                self.assertEqual(intent["violations"][0]["margin_uw"],-4000000)

    def test_capture_uses_new_input_instead_of_board_or_project_name(self):
        text = ["设计一个 ZX92Q 系统板，外接 CAN 收发器和 ADC", "一路隔离 CAN，三路 0～2.5 V 采样"]
        left, right = [analyze(request(text, name=n,project_id=n)) for n in ("io7","other88")]
        self.assertEqual(left["facts"], right["facts"])
        self.assertFalse(left["points"])
        self.assertEqual(left["status"], "clarify")
        self.assertIn("ZX92Q", [f["quote"] for f in left["facts"]])
        self.assertIn("三路", [f["quote"] for f in left["facts"]])
        self.assertTrue(any("采样率" in q for q in left["questions"]))
        self.assertFalse(any("端口角色" in q for q in left["questions"]))
        self.assertTrue(any("启动" in q for q in left["questions"]))
        self.assertTrue(any("隔离" in q for q in left["questions"]))
        self.assertFalse(left["release_allowed"])

    def test_incomplete_features_cannot_be_dropped(self):
        self.assertIsNotNone(plan(data(UART))["circuit"])
        for extra in ["需要 4 路模拟输入", "附加 PWM 输出", "扩展三路数字输入", "采样范围为 0 到 8 V",
                      "另加两个开关量输入", "DAC", "另需系统板", "2 路 ADC", "VCC=12v"]:
            with self.subTest(extra=extra):
                actual = plan(data(UART+"，"+extra))
                self.assertIsNone(actual["circuit"])
                self.assertNotEqual(actual["status"],"review_required")
                self.assertTrue(actual["gaps"])

    def test_range_is_local_to_the_signal_not_the_entire_turn(self):
        r = analyze(request(["输入 24 V，ADC 采样 0 到 1.5 V，输出 5 V 持续 1 A"]))
        self.assertEqual([p["mv"] for p in r["points"]], [24000,5000])
        self.assertFalse(any(f["kind"]=="analog_range" for f in analyze(request(["9-24V 供电，另加 ADC"]))["facts"]))
        r = analyze(request(["SPI 接口，2 路 5V 到 0V 采样"]))
        self.assertTrue(any("量程" in q for q in r["questions"]))

    def test_explicit_replies_are_not_asked_again(self):
        r = analyze(request(["双路 ADC 模拟输入", "2路 0~1 V 采样，16 位，100 SPS，非隔离"]))
        self.assertFalse(any("采样率" in q or "量程" in q or "通道数" in q for q in r["questions"]))

    def test_dense_device_is_not_truncated(self):
        from copperpact.sheet import prepare
        design = dict(schema="copperpact.sheet.v2", project_id="instrument", name="instrument",
                      source="spec", parts={"controller":["U77","C123"]}, nets={}, nc=[])
        expected = dict(schema="copperpact.expected.v1", project_id="instrument", source="manual", pins={})
        binding = dict(name="custom", device="1"*32, footprint="2"*32, roles=["x"]*37)
        library = dict(schema="copperpact.bindings.v1", source="catalog", parts={"C123":binding})
        with self.assertRaisesRegex(ValueError,"U77.*37.*12"):
            prepare(design, expected, library)
