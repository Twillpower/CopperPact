"""跨进程验收中文、JSON 与失败时的目录保护，不需要任何真实工程。"""

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.test_entry import ROOT, run_cli


def snapshot(root: Path) -> dict[str, str]:
    # 同时比较文件路径、内容和目录，连意外生成的空输出目录也保留为差异。
    return {p.relative_to(root).as_posix():
            "dir" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*")}


class PowerCliTests(unittest.TestCase):
    def test_refusal_protects_files(self):
        # 在临时目录复制源码，绝不把真实 EDA 文件当故障注入对象。
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "copperpact").mkdir()
            for source in (ROOT / "copperpact").glob("*.py"):
                shutil.copyfile(source, root / "copperpact" / source.name)
            (root / "original.eprj3").write_bytes(b"synthetic original, not an EDA file")
            (root / "runs").mkdir()
            (root / "runs" / "old.json").write_bytes(b'{"status":"obsolete"}')
            before = snapshot(root)
            result = run_cli("power", "--voltage", "24V", "--current", "2A", cwd=root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stderr, "")
            for text in ("48 W", "超出 18 W", "拒绝", "1250 mA"):
                self.assertIn(text, result.stdout)
            self.assertEqual(snapshot(root), before)

    def test_json_exit_contract(self):
        cases = [
            (["--voltage", "24V", "--current", "2A"], 1, "rejected", ["nominal_power"]),
            (["--voltage", "24 V", "--current", "1A"], 0, "screened", []),
            (["--current", "1A"], 3, "clarify", ["missing_voltage"]),
            (["--voltage", "24", "--current", "2A"], 2, "invalid", ["invalid_voltage"]),
        ]
        for args, code, status, issues in cases:
            with self.subTest(args=args):
                result = run_cli("power", *args, "--json")
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stderr, "")
                data = json.loads(result.stdout)
                self.assertEqual(data["schema"], "copperpact.power.v1")
                self.assertEqual(data["profile"], "LoadLab 30")
                self.assertEqual(data["limits"]["max_uw"], 30_000_000)
                self.assertEqual(data["status"], status)
                self.assertEqual(data["issues"], issues)
                if code in (2, 3):
                    self.assertEqual(data["points"], [])
                    self.assertIsNone(data["ceiling_ma"])
                else:
                    point, = data["points"]
                    self.assertEqual(point["margin_uw"], -18_000_000 if code else 6_000_000)

    def test_maximum_voltage(self):
        result = run_cli("power", "--voltage=24V", "--current=1250mA", "--max-voltage=26.4V")
        self.assertEqual(result.returncode, 1)
        for text in ("余量 0 W", "33 W", "超出 3 W", "1136 mA"):
            self.assertIn(text, result.stdout)

    def test_missing_current(self):
        result = run_cli("power", "--voltage", "24V")
        self.assertEqual(result.returncode, 3)
        self.assertIn("请提供持续吸收电流", result.stdout)

    def test_reject_ambiguous_cli(self):
        for extra in ("--current=1A", "--voltage=5V", "--max-voltage=25V", "--vol=5V", "--limit=60W"):
            with self.subTest(extra=extra):
                result = run_cli("power", "--voltage", "24V", "--current", "2A",
                                 "--max-voltage", "26V", extra, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("copperpact", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
