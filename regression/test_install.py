"""Opt-in offline wheel smoke test. Build dependencies must already be installed."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


class InstalledTests(unittest.TestCase):
    def test_wheel_without_assets(self):
        # Keep pip's nested wheel cache below Windows' legacy path length limit.
        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        env = dict(os.environ, TEMP=str(base), TMP=str(base), TMPDIR=str(base))
        source, target, work = (base / name for name in ("source", "installed", "work"))
        work.mkdir()
        root = Path(__file__).resolve().parents[1]
        shutil.copytree(root / "copperpact", source / "copperpact",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
            shutil.copy(root / name, source)
        for action, options in [("wheel", ["--no-build-isolation", "--wheel-dir", str(base), str(source)]),
                                ("install", ["--target", str(target)])]:
            if action == "install":
                wheel, = base.glob("*.whl")
                with zipfile.ZipFile(wheel) as z:
                    self.assertTrue(all(p.startswith("copperpact/") or ".dist-info/" in p
                                        for p in z.namelist()))
                options.append(str(wheel))
            cmd = [sys.executable, "-B", "-X", "utf8", "-m", "pip", "--isolated",
                   "--disable-pip-version-check", action, "--no-deps", "--no-index", "--no-cache-dir"]
            p = subprocess.run(cmd + options, cwd=work, capture_output=True, timeout=90, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)

        def run(code, *args):
            # The isolated child has no current directory, site-packages or source tree on sys.path.
            bootstrap = "import sys; sys.path.insert(0,sys.argv.pop(1)); from copperpact.cli import main; sys.exit(main())"
            p = subprocess.run([sys.executable, "-B", "-I", "-S", "-X", "utf8", "-c",
                                bootstrap, str(target), *args], cwd=work, capture_output=True,
                               encoding="utf8", timeout=20)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            return p

        run(0, "--help")
        run(0, "power", "--voltage", "9V", "--current", "1A", "--limit", "9W")
        first = run(3, "wish", "做一块 USB 转 RS485 通信板", "--json", "--save")
        saved = first.stderr.strip()
        self.assertEqual(json.loads(run(3, "preview", saved, "--json").stdout), json.loads(first.stdout))
        run(1, "wish", "负载功率上限 24W，20V 持续 2A")
        run(6, "design", "not-opened")
        run(6, "schematic", "not-opened")
