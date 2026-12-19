import io
import json
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact.cli import main
from copperpact.intent import analyze, request
from copperpact.planning import compare, plan, replay


USB = "USB 转 RS485，USB 供电，两线半双工，非隔离，115200 波特，自动方向控制，外部终端电阻"
UART = "已有 UART 转 RS485，外部供电，两线半双工，无隔离，115.2 kbps，硬件方向控制，外部终端电阻"


def data(text, project="x", **params):
    settings = dict(mv=3300, logic_mv=3300, available_ma=100, allocations_ma={"line": 70},
                    resources={"tx": "P1", "rx": "P2", "enable": "P3"})
    if text == USB:
        settings.update(mv=5000, logic_mv=5000, allocations_ma={"bridge": 20, "line": 70}, resources={})
    return dict(schema="copperpact.planning.v1", request=request([text], project_id=project),
                parameters={**settings, **params})


class PlanningTests(unittest.TestCase):
    def execute(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([*args, "--json"])
        return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue().strip()

    def test_from_intent(self):
        source = data(UART)
        source["request"] = analyze(source["request"])
        p = plan(source)
        self.assertEqual(p["status"], "review_required")
        self.assertEqual(p["parameters"]["rate_bps"], 115200)
        self.assertEqual(p["intent_revision"], source["request"]["revision"])
        self.assertEqual(p["circuit"]["intent_revision"], p["intent_revision"])
        self.assertEqual(set(p["verification"].values()), {"not_run"})
        self.assertFalse(p["release_allowed"])
        source["request"]["turns"][0] = USB
        with self.assertRaises(ValueError):
            plan(source)

    def test_cli_g09(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp), patch("subprocess.run") as host:
            paths = []
            for text in (USB, UART, UART.replace("无隔离", "必须隔离")):
                Path("job.json").write_text(json.dumps(data(text)), encoding="utf8")
                code, report, path = self.execute("plan", "job.json", "--save")
                self.assertEqual(code, 6 if "必须" in text else 5, (report, path))
                self.assertEqual(self.execute("preview", path)[:2], (code, report))
                paths.append(path)
            code, diff, _ = self.execute("compare", *paths[:2])
            self.assertEqual(code, 5)
            self.assertEqual(diff["removed"], ["bridge", "bridge.aux", "bridge.bypass"])
            self.assertEqual(diff["retained"], ["rs485.a", "rs485.b"])
            self.assertEqual(diff["direction"], ["auto", "hardware"])
            self.assertEqual([r["margin_ma"] for r in diff["rail"]], [10, 30])
            self.assertEqual(diff["nets"]["uart.enable"]["extra"], ["in.enable"])
            code, blocked, _ = self.execute("compare", *paths[1:])
            self.assertEqual(code, 6)
            self.assertNotIn("removed", blocked)
            self.assertIn("isolated_power", blocked["gaps"])
            self.assertIn("data_isolation", blocked["gaps"])
            host.assert_not_called()

    def test_revision_and_tamper(self):
        first, next_plan = plan(data(USB)), plan(data(UART, "y"))
        with self.assertRaises(ValueError):
            compare(first, next_plan)
        first["circuit"]["nets"]["rs485.a"].append("line.7")
        with self.assertRaises(ValueError):
            replay(first)

    def test_r1_constraints(self):
        for limit, status in [(30, "rejected"), (48, "unsupported"), (60, "unsupported")]:
            p = plan(data(f"负载功率上限 {limit}W，24V 持续吸收 2A"))
            self.assertEqual(p["status"], status)
            self.assertEqual(p["checks"][0]["margin_uw"], (limit-48)*1000000)
            self.assertIsNone(p["circuit"])
        self.assertEqual(plan(data("USB 转 RS485"))["status"], "clarify")
        self.assertEqual(plan(data(UART.replace("无隔离", "需要隔离，必须共地")))["status"], "rejected")

    def test_unsupported(self):
        for text in [UART.replace("外部终端", "板上终端"), UART.replace("硬件方向", "软件方向"),
                     UART.replace("UART 转 RS485", "RS485 转 UART"), UART + "，还要 CAN",
                     UART + "，9600 bps", UART + "，预算 5 元", UART + "，禁止共地",
                     UART.replace("硬件方向", "不要硬件方向")]:
            with self.subTest(text=text):
                self.assertIsNone(plan(data(text))["circuit"])
        with self.assertRaises(ValueError):
            plan(data(UART, isolated=False))
        with self.assertRaises(ValueError):
            plan({"schema": "wrong", "request": [], "parameters": {}})
        p = plan(dict(data(UART), parameters={}))
        self.assertEqual(p["status"], "clarify")
        self.assertIn("logic_mv", p["questions"][0])
