"""封闭模拟网表。引脚极性、反馈方向和断路执行器分别注错。"""

import unittest
from unittest.mock import patch

from copperpact.design import prepare
from copperpact.eda import EdaError
from copperpact.schematic import generate, verify
from tests.test_feedback import BENCH, feedback, record


def power():
    data = feedback()
    data["parts"] += [
        record("J3", "C8465", None, "INPUT_POS AGND", "WJ500V-5.08-2P"),
        record("F1", "C27515", None, "INPUT_POS DUT_POS", "0451004.MRL"),
        record("D1", "C19229", None, "DUT_POS REV_OK", "SS510C"),
        record("K1", "C53562", None, "AUX_12V COIL_LOW LOAD_D REV_OK", "HF32F-G/012-HS"),
        record("Q1", "C3290688", None, "GATE LOAD_D SH_HI", "IXTH75N10L2"),
        record("R9", "C2994645", "50mΩ", "SH_HI AGND", "HoLLR2512-3W-50mR-1%"),
        record("D2", "C2099", None, "AUX_12V COIL_LOW", "1N4148W"),
        record("J4", "C8465", None, "COIL_LOW AGND", "WJ500V-5.08-2P"),
    ]
    packages = ["插件,P=5.08mm", "2410", "SMC(DO-214AB)", "插件,18.4x10.2mm",
                "TO-247", "2512", "SOD-123", "插件,P=5.08mm"]
    for part, package in zip(data["parts"][-8:], packages, strict=True):
        part["package"] = package
    return data


class PowerStageTests(unittest.TestCase):
    def test_full_graph(self):
        self.assertEqual(verify(power(), "power"), {"parts": 21, "pins": 55, "nets": 16})
        with self.assertRaises(EdaError):
            verify(feedback(), "power")

    def test_wrong_polarity_or_contact(self):
        for ref, a, b in [("D1", "1", "2"), ("D2", "1", "2"), ("K1", "1", "4"),
                          ("Q1", "2", "3"), ("U1", "5", "6"), ("J3", "1", "2")]:
            data = power()
            pins = next(p["pins"] for p in data["parts"] if p["ref"] == ref)
            pins[a], pins[b] = pins[b], pins[a]
            with self.assertRaisesRegex(EdaError, ref):
                verify(data, "power")

    def test_shunt_and_breaker(self):
        for ref, pin, net in [("R9", "2", "SH_HI"), ("Q1", "2", "REV_OK"),
                              ("J4", "1", "AGND"), ("F1", "1", "DUT_POS")]:
            data = power()
            next(p for p in data["parts"] if p["ref"] == ref)["pins"][pin] = net
            with self.assertRaisesRegex(EdaError, ref):
                verify(data, "power")

    def test_wrong_part(self):
        for ref, key, value in [("Q1", "mpn", "IXTH75N10"), ("R9", "value", "50Ω"),
                                ("R9", "part", "C52175205"), ("D1", "mpn", "SS510"),
                                ("Q1", "package", "TO-220"), ("D1", "package", "SMA")]:
            data = power()
            next(p for p in data["parts"] if p["ref"] == ref)[key] = value
            with self.assertRaisesRegex(EdaError, ref):
                verify(data, "power")

    @patch("copperpact.schematic.Project")
    def test_stale_assumptions(self, host):
        draft = prepare(BENCH)
        draft["assumptions"]["shunt_mohm"] = 100
        with patch("copperpact.schematic.prepare", return_value=draft), self.assertRaises(EdaError):
            generate(BENCH, "power")
        host.assert_not_called()
