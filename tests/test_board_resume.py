"""A project's closed, independently checked sheet may be reused for PCB only."""

from contextlib import chdir
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import project_files
from copperpact.assistant import Conversation, preview_sheet
from copperpact.contract import digest
from copperpact.project_dialog import ProjectDialog
from copperpact.sheet import observation_key
from tests.test_board_chain import profile, save, sheet


class BoardResumeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected host")))
        self.enterContext(patch("copperpact.codex.propose", side_effect=AssertionError("model")))
        self.app = ProjectDialog(Conversation(allow_eda=True), Path("projects"))
        self.act("project_create", name="连接板")
        self.folder = Path(self.app.project["folder"])
        self.job, obs, records = sheet()
        self.job["page"]["shapes"] = {
            code: dict(body=[-5, -5, 5, 5], pins=[[0, -10, "bottom"], [0, 10, "top"]])
            for code in ("C1", "C2")}
        obs.update(observation_key(self.job))
        self.run_dir = save(Path.cwd() / "runs/drawing-connector", self.job, obs, records)
        report = self.read("report")
        report.update(bridge="offline", folder=self.run_dir.as_posix())
        self.write("report", report)
        self.chat = self.app.chat
        self.chat.view["preview"] = preview_sheet(self.job, "hand", observed=obs)
        self.chat._verified(report, self.job)
        self.app._record("create")
        project_files.archive(self.folder, self.chat)
        self.act("reset")
        self.item, = self.app.artifacts
        self.copy = self.folder / "drawings" / self.item["id"] / "Circuit/P1.esch2"

    def act(self, action, **payload):
        self.app.advance(dict(action=action, revision=self.app.chat.revision, **payload))

    def resume(self):
        self.act("project_resume", id=self.item["id"])

    def read(self, record):
        return json.loads((self.run_dir / (record + ".json")).read_text("utf8"))

    def write(self, record, value):
        (self.run_dir / (record + ".json")).write_text(json.dumps(value), encoding="utf8")

    def test_guided_board_only_and_project_history(self):
        self.resume()
        self.act("board_guide", text="36 × 25 mm", native=False)
        state = self.app.state()
        self.assertEqual(state["board"]["dimensions"], [36000, 25000])
        project = state["workspace"]["current"]
        self.assertIn("36 × 25 mm", project["documents"][-1]["content"])
        with self.assertRaises(ValueError):
            self.act("board_guide", text="无效约束", native=False)
        self.assertFalse(any("无效约束" in x["text"] for x in self.app.project["knowledge"]))
        self.copy.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.act("board_guide", text="自动推荐", native=False)

    def test_restart_and_replan_without_grant_or_selection(self):
        self.app = ProjectDialog(Conversation(allow_eda=True), Path("projects"))
        self.act("project_open", id=self.folder.name)
        self.assertIn("仅接续 PCB", self.app.artifacts[0]["name"])
        self.resume()
        state = self.app.state()
        self.assertTrue(state["board_only"])
        self.assertEqual(state["stage"], "verified")
        self.assertEqual(state["preview"]["source"], "hand")
        self.assertNotIn("study", state)
        self.assertNotIn("approval", state)
        self.assertFalse(state["release_allowed"])
        with self.assertRaisesRegex(ValueError, "板级"):
            self.act("send", text="修改原理图", model="codex")
        with self.assertRaisesRegex(ValueError, "板级"):
            self.act("create", approval="old")
        with self.assertRaisesRegex(ValueError, "当前板级预览"):
            self.act("export", approval="old")
        self.act("board", profile=profile(), native=False)
        before = self.app.state()["board"]
        self.assertEqual(before["source"]["drawing_sha256"], digest(self.job))
        self.assertIn("<svg", before["image"])
        self.resume()
        self.assertNotIn("board", self.app.state())
        with self.assertRaisesRegex(ValueError, "当前板级预览"):
            self.act("export", approval=before["approval"])
        constraints = profile()
        constraints["board"][2] += 1000
        self.act("board", profile=constraints, native=False)
        self.assertNotEqual(before["approval"], self.app.state()["board"]["approval"])
        self.act("export", approval=self.app.state()["board"]["approval"])
        self.assertFalse(self.app.state()["board"]["native"])
        self.assertFalse((self.run_dir / "selection.json").exists())
        self.act("reset")
        self.assertNotIn("board_only", self.app.state())

    def test_selection_required_never_downgrades_or_imports(self):
        self.assertFalse(project_files.versions(self.folder, False)[0]["can_resume"])
        with self.assertRaises(ValueError):
            project_files.load_verified(self.run_dir / "Circuit/Circuit.eprj3", Conversation(allow_eda=True))
        self.write("selection", {})
        self.assertFalse(project_files.versions(self.folder, True)[0]["can_resume"])
        with self.assertRaisesRegex(ValueError, "选型"):
            self.resume()
        self.chat.automatic = True
        self.chat.view["study"] = dict(manual={})
        project_files.archive(self.folder, self.chat)
        formal, = [row for row in project_files.versions(self.folder, True) if row["can_resume"]]
        (self.run_dir / "selection.json").unlink()
        with self.assertRaisesRegex(ValueError, "选型"):
            project_files.resume(self.folder, formal["id"], self.app.chat)
        self.assertFalse(next(row["can_resume"] for row in project_files.versions(self.folder, True)
                              if row["id"] == formal["id"]))

    def test_different_project_cannot_claim_even_an_identical_archive(self):
        self.act("project_create", name="测试转接板")
        other = Path(self.app.project["folder"])
        project_files.archive(other, self.chat)
        self.act("reset")
        with self.assertRaisesRegex(ValueError, "逐脚依据"):
            self.act("project_resume", id=self.app.artifacts[0]["id"])
        self.assertEqual(self.app.chat.stage, "start")

    def test_reopen_pin_drc_and_report_binding(self):
        obs, report = self.read("observed"), self.read("report")
        for change in (dict(preview_sha256=""), dict(receipt_sha256=""), dict(input_sha256=""),
                       dict(folder="another"), dict(observation_identity="unbound"), dict(release_allowed=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.write("report", dict(report, **change))
                self.resume()
        wrong = dict(obs["parts"][0], pins=["B", "A"])
        for change in (dict(reopened=False), dict(drc=["warning"]), dict(parts=[wrong, obs["parts"][1]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                altered = dict(obs, **change)
                self.write("observed", altered)
                self.write("report", dict(report, observed_sha256=digest(altered)))
                self.resume()
        self.assertEqual(self.app.chat.stage, "start")

    def test_preview_and_export_recheck_both_copies_and_report(self):
        self.resume()
        self.act("board", profile=profile(), native=False)
        approval = self.app.state()["board"]["approval"]
        with patch("copperpact.board_flow.execute") as execute:
            for path in (self.copy, self.run_dir / "Circuit/P1.esch2"):
                raw = path.read_bytes()
                path.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    self.resume()
                with self.assertRaises(ValueError):
                    self.act("board", profile=profile(), native=False)
                with self.assertRaises(ValueError):
                    self.act("export", approval=approval)
                path.write_bytes(raw)
            self.write("report", dict(self.read("report"), bridge="replacement"))
            with self.assertRaisesRegex(ValueError, "报告"):
                self.act("export", approval=approval)
            execute.assert_not_called()
