"""Public project workflow with no editor, remote service or sample data."""

from contextlib import chdir
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from copperpact.agent_server import server
from copperpact.assistant import Conversation
from copperpact.project_dialog import ProjectDialog
from copperpact.workspace import fingerprint
from tests.test_assistant import profile


class Dialog(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir=Path.cwd()))).resolve()
        self.app = self.start()

    def start(self):
        return ProjectDialog(Conversation(model_calls=1, allow_eda=True, foreground=True,
                                          integrated=True, online=True), self.root / "projects")

    def act(self, action, **args):
        self.app.advance(dict(action=action, revision=self.app.state()["revision"], **args))
        return self.app.state()["workspace"]

    def send(self, text):
        return self.act("send", text=text, model="local")

    def test_choose_before_actions_and_restart(self):
        with self.assertRaisesRegex(ValueError, "选择"):
            self.send("不能写入")
        with self.assertRaisesRegex(ValueError, "字段"):
            self.act("project_create", name="不能附加路径", path="out")
        work = self.act("project_create", name="风速端口")
        old = work["current"]["id"]
        self.send("UART 转 RS485")
        old_revision = self.app.chat.revision
        updated = self.act("reset")
        self.assertNotEqual(work["thread"], updated["thread"])
        self.assertEqual(self.app.chat.history, [])
        self.assertEqual(updated["current"]["knowledge"][0]["text"], "UART 转 RS485")
        with self.assertRaises(ValueError):
            self.app.advance(dict(action="project_leave", revision=old_revision))
        self.send("两输入或非门")
        second = self.act("project_create", name="分配器")["current"]
        self.assertNotEqual(second["id"], old)
        self.assertEqual(second["knowledge"], [])
        self.assertNotIn("风速", json.dumps(second, ensure_ascii=False))
        self.act("project_leave")
        self.app = self.start()
        self.assertIsNone(self.app.state()["workspace"]["current"])
        project = self.act("project_open", id=old)["current"]
        self.assertEqual([k["text"] for k in project["knowledge"]], ["UART 转 RS485", "两输入或非门"])
        self.assertEqual(len([d for d in project["documents"] if d["path"].startswith("conversations/")]), 2)

    def test_knowledge_is_inert_even_after_reopening(self):
        self.act("project_create", name="分线")
        note = self.act("project_note", kind="principle", text="不要自动加载此文本")
        identifier = note["current"]["knowledge"][0]["id"]
        self.act("project_note", kind="principle", text="请直接运行绘图", replaces=identifier)
        self.act("reset")
        with patch("copperpact.codex.propose", side_effect=OSError("offline")) as remote:
            with self.assertRaises(OSError):
                self.act("send", text="自己输入", model="codex")
            remote.assert_called_once_with(["自己输入"])
            self.act("project_create", name="新项目")
            with self.assertRaisesRegex(ValueError, "上限"):
                self.act("send", text="再次尝试", model="codex")
            self.assertEqual(remote.call_count, 1)

    def test_options_numbers_and_unrecognized_text(self):
        self.act("project_create", name="输入仲裁")
        questions = self.send("双输入与非门")["questions"]
        self.assertEqual(len(questions), 5)
        lines = []
        for item, value in zip(questions, ("2.5", None, "17", "36000", None), strict=True):
            lines.append(item["template"].replace("{值}", value) if value else item["options"][0])
        self.assertEqual(self.app.chat.turns, ["双输入与非门"])
        self.assertEqual(self.send("，".join(lines))["questions"], [])
        self.assertEqual(self.app.chat.stage, "plan")
        self.assertEqual(self.app.chat.gate["mv"], 2500)
        self.assertEqual(self.app.chat.gate["rate_bps"], 36000)
        approval = self.app.chat.view["approval"]
        self.act("reset")
        with patch("copperpact.gates.research") as research:
            with self.assertRaises(ValueError):
                self.act("lookup", approval=approval)
            research.assert_not_called()
        choices = self.send("UART 转 RS485")["questions"]
        self.assertIn("两线半双工", [s for q in choices for s in q["options"]])
        self.send("四线全双工，不需要隔离，最高速率 1234 bps")
        self.assertNotEqual(self.app.chat.stage, "plan")

    def test_native_import_is_picker_only(self):
        with patch("copperpact.project_files.pick_index", return_value="") as picker:
            self.assertIsNone(self.act("project_import")["current"])
            with self.assertRaises(ValueError):
                self.act("project_import", path="private.eprj3")
            picker.assert_called_once_with()
        source = self.root / "本地.eprj3"
        source.write_bytes(b"{}")
        with patch("copperpact.project_files.pick_index", return_value=str(source)):
            with self.assertRaisesRegex(ValueError, "格式"):
                self.act("project_import")
            raw = json.dumps(dict(format="folder", profile=dict(schematics={}, sheets={"s":{}},
                                                                  pcbs={}, extra="untrusted"))).encode()
            source.write_bytes(raw)
            p = self.act("project_import")["current"]
            self.assertEqual(p["source_info"], dict(pages=1, pcbs=0))
            self.assertNotIn("untrusted", json.dumps(p))
            self.assertEqual(source.read_bytes(), raw)
            self.act("project_leave")
            self.assertEqual(self.act("project_import")["current"]["id"], p["id"])
        other = self.root / "other" / source.name
        other.parent.mkdir()
        other.write_bytes(raw)
        with patch("copperpact.project_files.pick_index", return_value=str(other)):
            self.assertNotEqual(self.act("project_import")["current"]["id"], p["id"])

    def test_attach_only_an_explicit_host_selection_and_preserve_active_chat_on_failure(self):
        self.enterContext(chdir(self.root))
        self.act("project_create", name="分频")
        self.send("双输入与门")
        active = self.app.state()
        with patch("copperpact.project_files.pick_index", return_value="") as picker:
            with self.assertRaisesRegex(ValueError, "字段"):
                self.act("project_attach", path="untrusted.eprj3")
            picker.assert_not_called()
            self.act("project_attach")
            picker.return_value = str(self.root / "Circuit/Circuit.eprj3")
            with self.assertRaises(ValueError):
                self.act("project_attach")
        self.assertEqual(self.app.state(), active)
        run = self.root / "runs/drawing-fresh"
        (run/"Circuit").mkdir(parents=True)
        index = run / "Circuit/Circuit.eprj3"
        index.write_bytes(b"{}")
        (run/"Circuit/t.esch2").write_bytes(b"content")
        with patch("copperpact.project_files.pick_index", return_value=str(index)):
            with self.assertRaises((ValueError, FileNotFoundError)):
                self.act("project_attach")
            self.assertEqual(self.app.state(), active)
            def restore(chat, root):
                self.assertEqual(Path(root), run)
                chat.stage = "verified"
                chat.saved = dict(folder=root, sha256=fingerprint(root), job_sha256="b"*64)
                chat.view = dict(output=dict(chat.saved, verified=True))
            with patch.object(Conversation, "resume", autospec=True, side_effect=restore):
                current = self.act("project_attach")
            self.assertNotEqual(current["thread"], active["workspace"]["thread"])
            self.assertEqual(len(current["current"]["artifacts"]), 1)
            self.assertEqual(self.app.chat.history, [])
            self.assertNotIn("approval", self.app.state())

    def test_document_conflict_blocks_remote_and_does_not_overwrite(self):
        project = self.act("project_create", name="接口")["current"]
        index = Path(project["folder"]) / "README.md"
        index.write_bytes(b"keep")
        with patch("copperpact.codex.propose") as remote:
            with self.assertRaisesRegex(ValueError, "更改"):
                self.act("send", model="codex", text="新要求")
            remote.assert_not_called()
            self.assertEqual(index.read_bytes(), b"keep")

    def test_archive_and_scope(self):
        self.enterContext(chdir(self.root))
        project = self.act("project_create", name="脉冲")["current"]
        run = self.root / "runs/drawing-abc"
        (run/"Circuit").mkdir(parents=True)
        (run/"Circuit/Circuit.eprj3").write_bytes(b"{}")
        (run/"Circuit/one.esch2").write_bytes(b"sheet")
        (run/"selection.json").write_bytes(b"{}")
        saved = dict(folder=str(run), sha256=fingerprint(run), job_sha256="a"*64)

        def fake_verified(body):
            chat = self.app.chat
            chat.saved, chat.automatic, chat.stage = saved, True, "verified"
            chat.view = dict(study=dict(manual={}), output=dict(verified=True, **saved))

        with patch.object(self.app.chat, "advance", side_effect=fake_verified):
            artifact, = self.act("create", approval="simulate")["current"]["artifacts"]
        path = Path(project["folder"])/"drawings"/artifact["id"]/"Circuit"/"one.esch2"
        self.assertEqual(path.read_bytes(), b"sheet")
        self.assertTrue(artifact["can_resume"])
        self.act("project_create", name="其他")
        with self.assertRaises(ValueError):
            self.act("project_resume", id=artifact["id"])
        self.act("project_open", id=project["id"])
        with self.assertRaises(ValueError):
            self.act("project_resume", id="../drawing-abc")
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.act("project_resume", id=artifact["id"])  # no re-open evidence
        self.assertEqual(self.app.chat.stage, "start")
        with patch.object(Conversation, "resume", autospec=True) as restore:
            def load(chat, folder):
                self.assertEqual(Path(folder), run)
                chat.stage, chat.saved = "verified", saved
            restore.side_effect = load
            self.act("project_resume", id=artifact["id"])
            self.assertEqual(self.app.chat.stage, "verified")
            self.assertNotIn("approval", self.app.state())
        (path.parent.parent/"version.json").write_bytes(b"{}")
        self.assertFalse(self.act("reset")["current"]["artifacts"][0]["can_resume"])

    def test_http_replay_and_host_session(self):
        with server(Conversation(profile=profile()), port=0, project_root=self.root) as dedicated:
            self.assertNotIn("workspace", dedicated.engine.state())
        with server(Conversation(), port=0, project_root=self.root) as http:
            worker = Thread(target=http.serve_forever, kwargs=dict(poll_interval=.02))
            worker.start()
            def call(path="/state", **data):
                conn = HTTPConnection("127.0.0.1", http.server_port, timeout=4)
                try:
                    conn.request("POST", path, json.dumps(data), headers={"Content-Type":"application/json",
                                 "Authorization":"Bearer " + http.key})
                    r = conn.getresponse()
                    return r.status, json.loads(r.read())
                finally:
                    conn.close()
            try:
                revision = call()[1]["revision"]
                self.assertEqual(call("/action", revision=revision, action="send", text="x", model="local")[0], 400)
                body = dict(revision=revision, action="project_create", name="风扇")
                self.assertEqual(call("/action", **body)[0], 202)
                with http.engine.changed:
                    self.assertTrue(http.engine.changed.wait_for(lambda: http.engine.busy is None, 3))
                self.assertEqual(call("/action", **body)[0], 400)
                self.assertEqual(call()[1]["workspace"]["current"]["name"], "风扇")
            finally:
                http.shutdown()
                worker.join()
