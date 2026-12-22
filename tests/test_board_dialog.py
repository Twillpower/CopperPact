"""The host can only act on a verified sheet belonging to this conversation."""

from contextlib import chdir, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact.assistant import Conversation
from copperpact.agent_server import Engine
from copperpact.board_flow import execute
from copperpact.cli import main
from copperpact.contract import digest
from copperpact.dual_dialog import recognize
from copperpact.workspace import fingerprint
from tests.test_board_chain import profile, sheet, save


class BoardDialogTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected host")))
        job, obs, records = sheet()
        self.root = save(Path("runs/drawing-closed"), job, obs, records)
        self.chat = Conversation()
        self.chat.project = job["project_id"]
        self.chat.view["preview"] = {}
        report = json.loads((self.root / "report.json").read_text("utf8"))
        report.update(folder=str(self.root), bridge="offline")
        self.chat._verified(report, job)
        self.sha = fingerprint(self.root)

    def act(self, action, **payload):
        self.chat.advance(dict(action=action, revision=self.chat.revision, **payload))

    def test_disambiguate_signal_count(self):
        text = "比较两路数字输入，异或门，接口含电源和地。供电 3.3 V，输入同电平，可用电流 7 mA，9600 bps，高阻输出"
        chat = Conversation(allow_eda=True, online=True)
        chat.advance(dict(revision=chat.revision, action="send", text=text, model="local"))
        self.assertEqual(chat.gate["truth"], "0110")
        self.assertFalse(chat.dual)
        for power in ("双路直流电源", "两路输入电源", "两路输入，升压和 LDO", "两路数字输入，三路电源"):
            self.assertTrue(recognize(power))

    def test_dialog_reject_then_replan_and_export(self):
        with self.assertRaisesRegex(ValueError, "未授权"):
            self.act("board", profile=profile(), native=True)
        old = self.chat.revision
        self.act("board", profile=profile(), native=False)
        before = self.chat.state()["board"]
        self.assertIn("<svg", before["image"])
        self.assertEqual(before["source"]["project_sha256"], self.sha)
        self.assertNotEqual(self.chat.revision, old)
        self.act("board", profile=profile(), native=False)
        with self.assertRaisesRegex(ValueError, "当前"):
            self.act("export", approval=before["approval"])
        self.act("export", approval=self.chat.view["board"]["approval"])
        self.assertTrue(Path(self.chat.view["board"]["package"]).is_file())
        self.assertEqual(fingerprint(self.root), self.sha)
        self.assertFalse(self.chat.state()["release_allowed"])
        self.assertEqual(self.chat.stage, "verified")
        self.assertIsNone(self.chat.board_request)
        with self.assertRaises(ValueError):
            self.act("export", approval=before["approval"])

    def test_async_host_rejects_request_paths_and_reset(self):
        engine = Engine(self.chat)
        engine.submit(dict(action="board", profile=profile(), native=False, revision=self.chat.revision))
        state = engine.state(wait=10)
        self.assertIsNone(state["busy"])
        self.assertEqual(state["board"]["nets"], 2)
        with self.assertRaisesRegex(ValueError, "字段"):
            self.act("export", folder="other", approval=state["board"]["approval"])
        self.act("reset")
        with self.assertRaisesRegex(ValueError, "核验"):
            self.act("export", approval=state["board"]["approval"])
        self.assertFalse(list(Path("runs").glob("board-*")))

    def test_command(self):
        cfg = Path("mechanical.json")
        cfg.write_text(json.dumps(profile()), encoding="utf8")
        def run(*args):
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(main(["board", str(self.root), str(cfg), "--json", *args]), 5)
            return json.loads(out.getvalue())
        preview = run()
        self.assertEqual(preview["board_sha256"], digest(preview["board"]))
        result = run("--approve", preview["approval"])
        self.assertFalse(result["native"])
        self.assertTrue(Path(result["package"]).is_file())

    def test_pending_manual_copy_blocks_board(self):
        self.act("board", profile=profile(), native=False)
        token = self.chat.view["board"]["approval"]
        self.chat.hand = self.root
        self.assertTrue(self.chat.state()["awaiting_manual"])
        with self.assertRaisesRegex(ValueError, "手改"):
            self.act("export", approval=token)
        with self.assertRaisesRegex(ValueError, "手改"):
            self.act("board", profile=profile(), native=False)
        self.assertFalse(list(Path("runs").glob("board-*")))

    def test_native_preview_checks_board_before_approval(self):
        self.chat.allow_eda = True
        with self.assertRaisesRegex(ValueError, "空白 PCB"):
            self.act("board", profile=profile(), native=True)
        self.assertIsNone(self.chat.board_request)

    def _simulated_export(self):
        """Use the offline layout with simulated host receipts, never a real PCB operation."""
        self.chat.allow_eda = True
        pre = execute(self.root, profile())
        pre.update(native=True, silk=[["J7", 4500, 7500, 3100, 9500, 42, 7]])
        layout = pre["board"]
        layout["parts"][0]["rotation"] = 90
        saved = dict(mode="eda", native=True, source=pre["source"], release_allowed=False,
                     board_sha256=digest(layout), package="output/review.zip", sha256="a"*64,
                     pcb=dict(project_sha256="c"*64, drc_errors=0, ratlines=0))
        pre["board_sha256"] = saved["board_sha256"]
        with patch("copperpact.board_flow.execute", side_effect=[deepcopy(pre), deepcopy(saved)]), \
                patch("copperpact.board_view.svg", return_value="<svg/>"):
            self.act("board", profile=profile(), native=True)
            state = self.chat.state()["board"]
            self.assertEqual(state["placements"][0][-2:], ["Top", 90])
            self.assertEqual(state["silk"], pre["silk"])
            self.act("export", approval=state["approval"])
        return dict(native=True, release_allowed=False, sha256=saved["sha256"],
                    project_sha256=saved["pcb"]["project_sha256"], fabrication=dict(
                        status="rejected", release_allowed=False, board_sha256=saved["board_sha256"],
                        mask_exact=False, mask_within_limits=True, checks=dict(
                            silk_line=dict(measured=144, limit=150, passed=False,
                                           bound="min", objects=["GTO"])),
                        failed=["silk_line"], pending=["assembly_reference"], assembly=dict(
                            consistent=True, complete=False, unverified=[{"ref": "J7"}], issues=[])))

    def test_process_explicit_current_package_only(self):
        choice = "jlc-green-1oz"
        with patch("copperpact.board_flow.audit_package") as audit:
            with self.assertRaisesRegex(ValueError, "原生 PCB"):
                self.act("process", process=choice)
            self.act("board", profile=profile(), native=False)
            with self.assertRaisesRegex(ValueError, "原生 PCB"):
                self.act("process", process=choice)
            self.act("export", approval=self.chat.view["board"]["approval"])
            with self.assertRaisesRegex(ValueError, "原生 PCB"):
                self.act("process", process=choice)
            audit.return_value = self._simulated_export()
            for field in ("package", "sha256", "folder", "assembly"):
                with self.assertRaisesRegex(ValueError, "字段"):
                    self.act("process", process=choice, **{field: "external"})
            with self.assertRaisesRegex(ValueError, "条件"):
                self.act("process", process={"process": choice})
            audit.assert_not_called()
            engine = Engine(self.chat)
            revision = self.chat.revision
            engine.submit(dict(action="process", revision=revision, process=choice))
            state = engine.state(wait=10)
            self.assertIsNone(state["busy"])
            self.assertNotIn("error", state)
            self.assertNotEqual(state["revision"], revision)
            self.assertFalse(state["release_allowed"])
            report = state["board"]["fabrication"]
            self.assertFalse(report["mask_exact"] or report["release_allowed"])
            self.assertTrue(report["mask_within_limits"])
            self.assertEqual(report["failed"], ["silk_line"])
            self.assertFalse(report["assembly"]["complete"])
            audit.assert_called_once_with("output/review.zip", "a"*64, process=choice)
            with self.assertRaisesRegex(ValueError, "过期"):
                engine.submit(dict(action="process", revision=revision, process=choice))
        self.assertEqual(fingerprint(self.root), self.sha)

    def test_process_does_not_reuse_old_results(self):
        choice = "jlc-green-1oz"
        result = self._simulated_export()
        with patch("copperpact.board_flow.audit_package", return_value=result):
            self.act("process", process=choice)
            self.assertIn("fabrication", self.chat.view["board"])
            result["project_sha256"] = "9"*64
            with self.assertRaisesRegex(ValueError, "不一致"):
                self.act("process", process=choice)
            self.assertNotIn("fabrication", self.chat.view["board"])
        # Read the missing archive. A failed check must not repeat the export.
        with self.assertRaises(FileNotFoundError):
            self.act("process", process=choice)
        self.assertEqual(self.chat.view["board"]["package"], "output/review.zip")
        self.act("board", profile=profile(), native=False)
        with self.assertRaisesRegex(ValueError, "原生 PCB"):
            self.act("process", process=choice)
        self.act("reset")
        self.assertIsNone(self.chat.board_archive)
        with self.assertRaisesRegex(ValueError, "核验"):
            self.act("process", process=choice)
