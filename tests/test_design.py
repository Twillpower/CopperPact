"""从需求文件到本机草案。保护原件、诊断失败、拒绝复用旧通过记录。"""

import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from copperpact.design import prepare
from tests.test_entry import ROOT, run_cli
from tests.test_power_cli import snapshot
from tests.test_requirements import draft, point

BENCH = ROOT / "examples/p2/bench.json"
CONFLICT = ROOT / "examples/p1/conflict.json"


class DesignTests(unittest.TestCase):
    def setUp(self):
        # 每个进程测试在独立目录运行，连 runs 是否出现也可检验。
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "copperpact").mkdir()
        for py in (ROOT / "copperpact").glob("*.py"):
            shutil.copyfile(py, self.root / "copperpact" / py.name)
        self.file = self.root / "requirements.json"

    def test_bench_and_peak(self):
        report = prepare(BENCH)
        self.assertEqual(report["status"], "review_required")
        self.assertIs(report["release_allowed"], False)
        self.assertEqual(report["input_sha256"], hashlib.sha256(BENCH.read_bytes()).hexdigest())
        self.assertEqual([case["group"] for case in report["cases"]], [1, 2, 3, 4, 5, 5])
        self.assertEqual(report["cases"][-1]["input"]["kind"], "maximum")
        self.assertEqual(report["cases"][-1]["mosfet_nominal_nw"], 26_350_000_000)
        self.assertIn("hot_dc_soa", report["review"])
        self.assertIn("nearest_code_over_limit", report["review"])
        self.assertEqual(report["requirements"]["proposal"]["preferences"], ["预算 180 元"])

    def test_real_cli_roundtrip(self):
        # 真实 P1 命令读取手写记录，无模型调用。直接把它的文件路径交给 P2。
        replay = run_cli("wish", "--replay", str(BENCH), "--save", cwd=self.root)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        original = self.root / replay.stderr.strip()
        before = original.read_bytes()
        paths = []
        for _ in range(2):
            run = run_cli("design", str(original), "--save", "--json", cwd=self.root)
            self.assertEqual(run.returncode, 5, run.stderr)
            saved = self.root / run.stderr.strip()
            self.assertEqual(saved.name, "design.json")
            self.assertEqual(json.loads(saved.read_text("utf-8")), json.loads(run.stdout))
            paths.append(saved)
        self.assertNotEqual(*paths)
        self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())
        self.assertEqual(original.read_bytes(), before)

    def test_no_save_by_default(self):
        before = snapshot(self.root)
        result = run_cli("design", str(BENCH), cwd=self.root)
        self.assertEqual(result.returncode, 5)
        self.assertIn("14.5500 W", result.stdout)
        self.assertEqual(snapshot(self.root), before)

    def test_blocked_requests_write_nothing(self):
        conflict = json.loads(CONFLICT.read_text("utf-8"))
        unknown = dict(conflict, turns=["电压未知，持续 1A"], proposal=draft(mode="unclear"))
        invalid = dict(conflict, turns=["24V 持续 1.0001A"], proposal=draft(point("24V", "1.0001A")))
        for record, code in [(unknown, 3), (conflict, 1), (invalid, 2)]:
            with self.subTest(code=code):
                self.file.write_text(json.dumps(record), encoding="utf-8")
                before = snapshot(self.root)
                result = run_cli("design", str(self.file), "--save", "--json", cwd=self.root)
                self.assertEqual(result.returncode, code)
                self.assertEqual(json.loads(result.stdout)["schema"], "copperpact.requirements.v1")
                self.assertEqual(snapshot(self.root), before)

    def test_stale_values_stop(self):
        for key, value in [("profile", "Other"), ("checks", []), ("questions", ["原有问题"]),
                           ("status", "rejected"), ("schema", "copperpact.design.v1")]:
            with self.subTest(field=key):
                record = json.loads(BENCH.read_text("utf-8"))
                record[key] = value
                self.file.write_text(json.dumps(record), encoding="utf-8")
                with self.assertRaises(ValueError):
                    prepare(self.file)

    def test_forged_success_and_invalid_files(self):
        conflict = json.loads(CONFLICT.read_text("utf-8"))
        for raw in (json.dumps(dict(conflict, status="screened")), '{"k":1,"k":2}', " " * 512001):
            self.file.write_text(raw, encoding="utf-8")
            result = run_cli("design", str(self.file), "--save", cwd=self.root)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertFalse((self.root / "runs").exists())

    def test_storage_failure(self):
        # runs 已被普通文件占用时不能覆盖它。
        blocker = self.root / "runs"
        blocker.write_bytes(b"existing")
        result = run_cli("design", str(BENCH), "--save", cwd=self.root)
        self.assertEqual(result.returncode, 4)
        self.assertEqual(blocker.read_bytes(), b"existing")
        self.assertNotIn("Traceback", result.stderr)
