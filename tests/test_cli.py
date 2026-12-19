from contextlib import chdir, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact.cli import main
from tests.test_entry import run_cli


class CliTests(unittest.TestCase):
    def execute(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([*args, "--json"])
        return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def test_text(self):
        p = run_cli("wish", "现有负载保持 30 W，要求在 24 V 持续吸收 2 A")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("超出 18 W", p.stdout)
        self.assertNotIn("LoadLab", p.stdout)

    def test_no_defaults(self):
        self.assertEqual(self.execute("power", "--voltage", "48V", "--current", "4A")[0], 3)
        self.assertEqual(self.execute("power", "--voltage", "48V", "--current", "4A",
                                      "--limit", "192W")[0], 0)
        self.assertEqual(self.execute("power", "--voltage", "24V", "--current", "1A",
                                      "--limit", "20W")[0], 1)
        self.assertEqual(self.execute("power", "--voltage", "24V", "--current", "1A",
                                      "--limit", "30W", "--max-voltage", "31V")[0], 1)

    def test_next_question_only(self):
        p = run_cli("wish", "做一块 USB 转 RS485 通信板")
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stdout.count("请确认 ·"), 1)

    def test_malformed_voltage_never_hides_behind_missing_current(self):
        self.assertEqual(self.execute("power", "--voltage", "not-volts")[0], 2)

    def test_unknown_version_fails_without_effects(self):
        with TemporaryDirectory() as tmp, chdir(tmp), patch("subprocess.run") as host:
            f = Path("record.json")
            f.write_text('{"schema":"copperpact.request.v99","status":"screened"}')
            self.assertEqual(self.execute("wish", "--replay", str(f), "--save")[0], 2)
            self.assertFalse(Path("runs").exists())
            host.assert_not_called()

    def test_save_replay_resume_and_tamper(self):
        with TemporaryDirectory() as tmp, chdir(tmp), patch("subprocess.run") as host:
            code, first, path = self.execute("wish", "USB 转 RS485", "--project", "x", "--save")
            self.assertEqual(code, 3)
            path = Path(path.strip())
            before = path.read_bytes()
            self.assertEqual(self.execute("preview", str(path))[1], first)
            self.assertEqual(self.execute("wish", "--replay", str(path))[1], first)
            for pid in ("other", "x"):
                code, second, _ = self.execute("wish", "--resume", str(path), "--project", pid,
                                               "--revision", first["revision"], "--reply", "USB 供电，无隔离")
                self.assertEqual(code, 2 if pid != "x" else 3)
            self.assertNotIn("隔离", str(second["questions"]))
            self.assertEqual(before, path.read_bytes())
            path.write_text(json.dumps(dict(first, status="screened")), encoding="utf8")
            self.assertEqual(self.execute("preview", str(path))[0], 2)
            host.assert_not_called()

    def test_import(self):
        with TemporaryDirectory() as tmp, chdir(tmp):
            p = Path("request.json")
            old = dict(schema="copperpact.requirements.v1", turns=["功率上限 20W，24V 持续 1A"],
                       proposal=dict(mode="continuous", must=[], preferences=[], questions=[],
                                     points=[dict(voltage="24V", current="1A", max_voltage=None)]))
            p.write_text(json.dumps(old), encoding="utf8")
            before = p.read_bytes()
            self.assertEqual(self.execute("wish", "--replay", str(p))[0], 2)
            self.assertEqual(self.execute("wish", "--import-v1", str(p))[0], 1)
            self.assertEqual(p.read_bytes(), before)
            self.assertFalse(Path("runs").exists())

    def test_no_legacy_execution(self):
        with TemporaryDirectory() as tmp, chdir(tmp), patch("subprocess.run") as host:
            for cmd in ("design", "schematic"):
                self.assertEqual(self.execute(cmd, "missing.json")[0], 6)
            self.assertFalse(list(Path.cwd().iterdir()))
            host.assert_not_called()

    def test_provider_not_a_command(self):
        meta = dict(kind="codex", provider="fake", cli="fake", model="fake", prompt_sha256="a"*64)
        with patch("copperpact.codex.propose", return_value=({"facts": [], "questions": []}, meta)) as model:
            code, r, _ = self.execute("wish", "--codex", "设计通讯模块", "--name", "private")
            model.assert_called_once_with(["设计通讯模块"])
            self.assertEqual(r["provider"], meta)
            self.assertEqual(code, 6)
