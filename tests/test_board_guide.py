"""Dialogue proposals use the same closed-sheet gate and checker as file input."""

from contextlib import chdir
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import board_guide
from copperpact.agent_server import Engine
from copperpact.assistant import Conversation
from copperpact.board_flow import execute
from copperpact.workspace import fingerprint
from tests.test_board_chain import profile, save, sheet


class GuideTests(unittest.TestCase):
    def test_native_ink_replans_only_via_conflict(self):
        from copperpact.ink_output import ViaInkConflict
        spec = dict(rules=dict(board_guide.defaults(), step=300))
        with patch("copperpact.board_flow.execute", side_effect=[ViaInkConflict("Q6"), {}]) as run:
            updated, _, failures = board_guide.native_preview("source", spec)
            self.assertEqual(failures, ["300 µm · Q6"])
            self.assertEqual(updated["rules"]["step"], 315)
            self.assertEqual(updated["silk"]["gap"], 180)
            self.assertEqual(run.call_args.args[1], updated)
            self.assertEqual(spec["rules"]["step"], 300)
            self.assertNotIn("silk", spec)
        for error, count in [(ValueError("source changed"), 1), (ViaInkConflict("Q7"), 4)]:
            with patch("copperpact.board_flow.execute", side_effect=error) as run:
                with self.assertRaises(ValueError):
                    board_guide.native_preview("source", spec)
                self.assertEqual(run.call_count, count)
                self.assertTrue(all(call.kwargs == {"native": True} for call in run.call_args_list))

    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected host")))
        self.enterContext(patch("copperpact.codex.propose", side_effect=AssertionError("unexpected model")))
        job, obs, records = sheet()
        self.root = save(Path("runs/drawing-fresh"), job, obs, records)
        self.chat = Conversation()
        self.chat.view["preview"] = {}
        report = json.loads((self.root / "report.json").read_text("utf8"))
        self.chat._verified(dict(report, folder=str(self.root), bridge="offline"), job)
        self.before = fingerprint(self.root)

    def act(self, action, **data):
        self.chat.advance(dict(action=action, revision=self.chat.revision, **data))

    def ask(self, text, native=False):
        self.act("board_guide", text=text, native=native)
        return self.chat.state()["board"]

    def test_auto_and_more_room(self):
        engine = Engine(self.chat)
        engine.submit(dict(action="board_guide", revision=self.chat.revision, text="自动推荐", native=False))
        state = engine.state(wait=10)
        self.assertNotIn("error", state)
        first = state["board"]
        self.assertEqual(first["nets"], 2)
        self.assertEqual(first["rules"], state["board_defaults"])
        self.assertIn("2 个封装", state["board_guide"]["summary"])
        second = self.ask("留更多空间")
        self.assertGreater(second["dimensions"][0], first["dimensions"][0])
        self.assertEqual(second["rules"], first["rules"])
        self.assertEqual(fingerprint(self.root), self.before)
        self.assertFalse(list(Path("runs").glob("board-*")))
        with self.assertRaisesRegex(ValueError, "当前"):
            self.act("export", approval=first["approval"])

    def test_incremental_placement_and_rules(self):
        first = self.ask("我想要 32.125 × 21 mm，j7 放在左侧，将 J9 放到右边")
        self.assertEqual(first["dimensions"], [32125, 21000])
        board = self.ask("线宽改为 0.25 毫米")
        self.assertEqual(board["dimensions"], first["dimensions"])
        self.assertEqual(board["rules"]["width"], 250)
        self.assertEqual(board["rules"]["clearance"], 200)
        actual = execute(self.root, self.chat.board_request[0])
        self.assertEqual(actual["board_sha256"], board["board_sha256"])
        boxes = {p["ref"]: p["box"] for p in actual["board"]["parts"]}
        self.assertLessEqual(boxes["J7"][2], 16062)
        self.assertGreaterEqual(boxes["J9"][0], 16063)
        self.ask("自动布局")
        self.assertEqual(self.chat.state()["board_guide"]["draft"]["sides"], {})
        self.act("reset")
        self.assertNotIn("board_guide", self.chat.state())
        self.assertNotIn("board_defaults", self.chat.state())

    def test_reject_partial_input_and_stale_confirmation(self):
        old = self.ask("自动推荐")
        for item in ["36×21", "36×21 cm", "30×20mm，禁止布线", "5×5mm",
                     "1 2×25mm", "0×15mm", "J7左，J7右", "J7左，自动布局", "44×22.2222mm",
                     "J9000左", "线宽 0.1 mm", "均衡，宽松", "写入PCB"]:
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.ask(item)
            self.assertIsNone(self.chat.board_request)
            self.assertNotIn("board", self.chat.view)
        with self.assertRaisesRegex(ValueError, "预览"):
            self.act("export", approval=old["approval"])
        self.assertFalse(list(Path("runs").glob("board-*")))

    def test_no_downgrade_or_unchecked_native(self):
        with self.assertRaisesRegex(ValueError, "未授权"):
            self.ask("推荐", True)
        self.chat.allow_eda = True
        with self.assertRaisesRegex(ValueError, "空白 PCB"):
            self.ask("自动推荐", True)
        self.assertNotIn("board", self.chat.state())
        self.assertIsNone(self.chat.board_request)
        self.chat.hand = self.root
        with self.assertRaisesRegex(ValueError, "手改"):
            self.ask("推荐")
        self.chat.hand = None
        self.chat.saved["sha256"] = "f"*64
        with self.assertRaisesRegex(ValueError, "变化"):
            self.ask("推荐")

    def test_advanced_is_not_overwritten(self):
        old = self.ask("自动推荐")
        self.act("board", profile=profile(), native=False)
        self.assertNotIn("board_defaults", self.chat.state())
        self.assertNotIn("board_guide", self.chat.view)
        with self.assertRaisesRegex(ValueError, "独立板级约束"):
            self.ask("宽松")
        self.assertEqual(self.chat.board_request[0], profile())
        with self.assertRaisesRegex(ValueError, "当前"):
            self.act("export", approval=old["approval"])

    def test_renamed_and_larger_geometry(self):
        sizes = []
        for name, width in [("CON47", 3800), ("K2", 3800), ("K2", 27000)]:
            part = dict(ref=name, box=[0,0,width,1200])
            draft = board_guide._parse(name+"放右侧", [name], None)
            self.assertEqual(draft["sides"], {name:"右"})
            sizes.append(board_guide._estimate([part], board_guide.defaults(), draft))
        self.assertEqual(sizes[0], sizes[1])
        self.assertGreater(sizes[2][0], 54000)
