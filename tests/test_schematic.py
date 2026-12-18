"""离线覆盖注错、写前拦截与会话保护。真实 CLI 验证另记。"""

from pathlib import Path
import unittest
from unittest.mock import patch

from copperpact.eda import EdaError, Project
from copperpact.schematic import generate, verify
from tests.test_design import BENCH, CONFLICT


def sample():
    rows = [
        ("R1", "C25810", "18kΩ", ["DAC_BUF", "SET_MID"]),
        ("R2", "C21190", "1kΩ", ["SET_MID", "I_SET"]),
        ("R3", "C21190", "1kΩ", ["I_SET", "AGND"]),
        ("R4", "C25805", "110kΩ", ["DUT_POS", "V_DIV"]),
        ("R5", "C25804", "10kΩ", ["V_DIV", "AGND"]),
        ("J1", "C124379", None, ["DAC_BUF", "I_SET", "AGND", "V_DIV", "DUT_POS"]),
    ]
    return {"rules": [], "parts": [
        dict(ref=r, uid="id"+r, part=c, value=v, footprint="fp",
             pins={str(i): name for i, name in enumerate(nets, 1)})
        for r, c, v, nets in rows]}


class FragmentTests(unittest.TestCase):
    def test_swap_with_no_drc(self):
        data = sample()
        verify(data)
        pins = data["parts"][-1]["pins"]
        pins["2"], pins["4"] = pins["4"], pins["2"]
        with self.assertRaisesRegex(EdaError, "J1.*I_SET"):
            verify(data)

    def test_attributes(self):
        for key, value in [("uid", "idR2"), ("ref", "R2"), ("part", "C21190"),
                           ("footprint", ""), ("value", "1kΩ")]:
            with self.subTest(key=key):
                data = sample()
                data["parts"][0][key] = value
                with self.assertRaises(EdaError):
                    verify(data)

    def test_missing_and_extra(self):
        data = sample()
        data["parts"].pop()
        with self.assertRaises(EdaError):
            verify(data)
        data = sample()
        data["parts"][0]["pins"]["3"] = "AGND"
        with self.assertRaises(EdaError):
            verify(data)

    def test_rules_must_run_and_pass(self):
        for rules in (None, [["warn", "SHOWFLOATING"]], [["error", "TEST"]]):
            with self.assertRaises(EdaError):
                verify(dict(sample(), rules=rules))

    @patch("copperpact.schematic.Project")
    def test_power_rejection_before_launch(self, host):
        self.assertEqual(generate(CONFLICT)["status"], "rejected")
        with patch("copperpact.coordination.TRIPS", ()):
            self.assertEqual(generate(BENCH)["status"], "rejected")
        host.assert_not_called()

    def test_guard(self):
        project = Project.__new__(Project)
        project.sid = "new"
        project.path = Path.cwd() / "test.eprj3"
        own = dict(origin="cli", headless=True, path=str(project.path))
        for change in [dict(origin="user"), dict(headless=False), dict(path="other.eprj3")]:
            with patch.object(project, "sessions", return_value={"new": dict(own, **change)}):
                with self.assertRaises(EdaError):
                    project.guard()

    def test_reused_session_not_closed(self):
        project = Project.__new__(Project)
        project.path = Path("test.eprj3")
        with patch.object(project, "sessions", return_value={"old": {}}), \
                patch.object(project, "call", return_value={"sessionId": "old"}) as call:
            with self.assertRaises(EdaError), project.opened():
                self.fail("reused session")
            self.assertEqual(call.call_count, 1)
