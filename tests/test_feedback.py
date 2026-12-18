"""按手册和 P4 端点表构造模拟回读，禁止从绘图脚本取期望。"""

import unittest
from unittest.mock import patch

from copperpact.design import prepare
from copperpact.eda import EdaError
from copperpact.schematic import generate, verify
from tests.test_design import BENCH, CONFLICT
from tests.test_schematic import sample


def record(ref, code, value, nets, mpn=None):
    return dict(ref=ref, uid="id"+ref, part=code, value=value, footprint="fp", mpn=mpn,
                pins={str(i): n for i, n in enumerate(nets.split(), 1)})


def feedback():
    data = sample()
    data["parts"] += [
        record("U1", "C5118858", None, "DAC_BUF DAC_BUF DAC_RAW AGND I_SET FB_NEG GATE_DRIVE AUX_12V",
               "TPA1882-SR"),
        record("C1", "C1591", "100nF", "AUX_12V AGND"),
        record("J2", "C124376", None, "AUX_12V AGND DAC_RAW"),
        record("R6", "C21190", "1kΩ", "SH_HI FB_NEG"),
        record("C2", "C1591", "100nF", "FB_NEG GATE_DRIVE"),
        record("R7", "C22775", "100Ω", "GATE_DRIVE GATE"),
        record("R8", "C17900", "100kΩ", "GATE SH_HI"),
    ]
    data["parts"][6]["package"] = "SOIC-8"
    return data


class FeedbackTests(unittest.TestCase):
    def test_signal_chain(self):
        self.assertEqual(verify(feedback(), "feedback"), {"parts": 13, "pins": 36, "nets": 12})

    def test_reversed_loop(self):
        data = feedback()
        pins = data["parts"][6]["pins"]
        pins["5"], pins["6"] = pins["6"], pins["5"]
        with self.assertRaisesRegex(EdaError, "U1 预期"):
            verify(data, "feedback")

    def test_compensation_and_pull_down(self):
        for ref, pin, net in [("C2", "2", "GATE"), ("R8", "2", "AGND"),
                              ("R6", "1", "I_SET"), ("U1", "2", "DAC_RAW")]:
            data = feedback()
            next(p for p in data["parts"] if p["ref"] == ref)["pins"][pin] = net
            with self.assertRaisesRegex(EdaError, ref):
                verify(data, "feedback")

    @patch("copperpact.schematic.Project")
    def test_guard_before_eda(self, host):
        self.assertEqual(generate(CONFLICT, "feedback")["status"], "rejected")
        draft = prepare(BENCH)
        draft["topology"]["feedback_trial"]["gate_ohm"] = 10
        with patch("copperpact.schematic.prepare", return_value=draft), self.assertRaises(EdaError):
            generate(BENCH, "feedback")
        host.assert_not_called()
