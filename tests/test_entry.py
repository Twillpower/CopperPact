"""从源码目录启动真实解释器，防止把外层同名练习包当成正式版本。"""

import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

import copperpact

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-S", "-m", "copperpact", *args],
        cwd=cwd, capture_output=True, encoding="utf-8", timeout=15,
    )


class EntryTests(unittest.TestCase):
    def test_package_origin_and_metadata(self):
        self.assertEqual(Path(copperpact.__file__).resolve(), ROOT / "copperpact/__init__.py")
        project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
        self.assertEqual(project["scripts"]["copperpact"], "copperpact.cli:main")
        self.assertEqual(project["dependencies"], [])

    def test_version(self):
        result = run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), f"CopperPact {copperpact.__version__}")
        self.assertEqual(result.stderr, "")

    def test_help(self):
        result = run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("铜契", result.stdout)

    def test_usage_errors(self):
        for args in [(), ("--vers",), ("unknown",)]:
            with self.subTest(args=args):
                result = run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("copperpact", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
