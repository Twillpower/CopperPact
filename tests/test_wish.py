"""跨进程复核退出码与落盘记录。真实模型只在显式联网实验使用。"""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact.cli import main
from copperpact.codex import HostError
from tests.test_entry import ROOT, run_cli
from tests.test_requirements import draft, point


class WishTests(unittest.TestCase):
    def test_explicit_mode(self):
        for args in [("24V",), ("--codex",), ("--replay", "f", "--reply", "x"),
                     ("--codex", "--replay", "f", "24V")]:
            with self.subTest(args=args):
                result = run_cli("wish", *args)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)

    def test_fixture(self):
        result = run_cli("wish", "--replay", "examples/p1/conflict.json", "--json")
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual(data["source"], {"kind": "replay"})
        self.assertEqual(data["status"], "rejected")
        self.assertEqual(data["checks"][0]["points"][0]["power_uw"], 48_000_000)

    def test_replay_distrusts_stale_results(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "changed.json"
            record = json.loads((ROOT / "examples/p1/conflict.json").read_text("utf-8"))
            record.update(status="screened", checks=[], source={"kind": "codex"})
            path.write_text(json.dumps(record), encoding="utf-8")
            result = run_cli("wish", "--replay", str(path))
            self.assertEqual(result.returncode, 1)
            self.assertIn("超出 18 W", result.stdout)
            self.assertEqual(json.loads(path.read_text("utf-8")), record)
            path.write_text('{"schema":"x","schema":"y"}', encoding="utf-8")
            bad = run_cli("wish", "--replay", str(path))
            self.assertEqual(bad.returncode, 2)
            self.assertIn("重复字段", bad.stderr)

    def test_reply_and_archive(self):
        # 每次运行重新构建原话数组，旧文件不作为下一次联网发送的隐式上下文。
        with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
            paths = []
            for extra, proposal, code in [
                ([], draft(mode="unclear"), 3),
                (["--reply", "持续 1A"], draft(point("24V", "1A")), 0),
            ]:
                out, err = io.StringIO(), io.StringIO()
                with patch("copperpact.codex.propose", return_value=(proposal, {"kind": "mock"})) as call:
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        self.assertEqual(main(["wish", "--codex", "24V", "--json", "--save", *extra]), code)
                call.assert_called_once_with(["24V", *extra[1:]])
                path = Path(err.getvalue().strip())
                self.assertEqual(path.name, "requirements.json")
                self.assertEqual(json.loads(path.read_text("utf-8")), json.loads(out.getvalue()))
                paths.append(path)
            self.assertNotEqual(*paths)
            self.assertEqual(json.loads(paths[0].read_text("utf-8"))["status"], "clarify")

    def test_failed_host_writes_nothing(self):
        with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
            with patch("copperpact.codex.propose", side_effect=HostError("不可用")):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(main(["wish", "--codex", "24V", "--save"]), 4)
            self.assertFalse(Path("runs").exists())
