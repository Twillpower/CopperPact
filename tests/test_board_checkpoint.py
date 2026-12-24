"""Native project checkpoints, including restart and stale recovery, with no editor."""
from contextlib import chdir
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from copperpact import board_checkpoint, board_visual, checkpoint, project_files
from copperpact.agent_server import Engine
from copperpact.assistant import Conversation, preview_sheet
from copperpact.library import EdaError
from copperpact.live_control import current
from copperpact.project_dialog import ProjectDialog
from copperpact.sheet import observation_key, verify
from copperpact.visual import Takeover
from copperpact.workspace import files_of, fingerprint
from tests.test_board_chain import profile
from tests.test_board_pth_chain import closed_sheet


class BoardCheckpoint(TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen",side_effect=AssertionError("host")))
        self.app = self.new()
        self.act("project_create",name="检测引出排")
        self.project = Path(self.app.project["folder"])
        self.root = closed_sheet().resolve()

        def read(name):
            return json.loads((self.root/name).read_text("utf8"))

        job, obs = read("drawing.json"), read("observed.json")
        job["page"]["shapes"] = {code:dict(body=[-5,-5,5,5], pins=[[0,-10,"bottom"],[0,10,"top"]])
                                 for code in ("C1","C2")}
        obs.update(observation_key(job))
        report = dict(read("report.json"),**verify(job,obs),bridge="offline",folder=self.root.as_posix())
        for name,item in (("drawing",job),("observed",obs),("report",report)):
            (self.root/(name+".json")).write_text(json.dumps(item), encoding="utf8")
        chat = self.app.chat
        chat.view["preview"] = preview_sheet(job,"hand",observed=obs)
        chat._verified(report,job)
        self.app._record("create")
        project_files.archive(self.project,chat)
        self.sha = fingerprint(self.root)
        self.act("board",profile=dict(profile(), board=[0,0,27100,15200]),native=True)
        self.assertTrue(self.app.state()["board"]["foreground"])

    def new(self):
        return ProjectDialog(Conversation(allow_eda=True,foreground=True),Path("projects"))

    def act(self,action,**data):
        self.app.advance(dict(action=action,revision=self.app.chat.revision,**data))

    def run_until_pause(self, resumed=False, *, takeover=False):
        engine = Engine(self.app)
        begin = self.app.state()["board"]["approval"]

        def paused(root, sha, board, **kwargs):
            control = current.get()
            self.assertIs(control.chat,self.app.chat)
            journal = control.board_journal
            self.assertEqual(journal.resume is not None,resumed)
            self.assertEqual(control.board["board_sha256"],journal.board_sha256)
            with control.panel(kind="pcb"):
                control.attach("drawing-synthetic","unit")
                poll = dict(client="a"*32,page="unit")
                first = control.request(poll)
                control.discuss(dict(poll,task=first["task"],seq=first["seq"],text="J9 接到哪里",model="local"))
                journal.save(Path("drawing-synthetic"),board_visual.labels(board),0,(files_of(root),sha,{}))
            if takeover:
                raise Takeover("已交给你编辑")
            raise EdaError("模拟回执失败")

        with patch("copperpact.board_native.apply",side_effect=paused) as native:
            engine._work(dict(action="export",revision=self.app.chat.revision,approval=begin))
            native.assert_called_once()
        if takeover:
            self.assertNotIn("error",engine.state())
            self.assertIn("已交给你编辑",self.app.chat.history[-1]["text"])
        else:
            self.assertIn("模拟回执失败",engine.state().get("error",""))
        self.assertTrue(any("J9" in row["text"] for row in self.app.chat.history if row.get("live")))
        self.assertIsNone(self.app.chat.board_request)
        self.assertEqual(fingerprint(self.root),self.sha)
        return begin

    def restart(self):
        self.app = self.new()
        self.act("project_open",id=self.project.name)
        item, = self.app.state()["workspace"]["current"]["checkpoints"]
        self.assertEqual((item["kind"],item["index"]),("pcb",0))
        return item["id"]

    def test_reapproval_restores_new_copy_and_retains_original(self):
        old = self.run_until_pause(takeover=True)
        key = self.restart()
        original = board_checkpoint.load(self.project,key)
        self.act("project_checkpoint",id=key)
        result = self.app.state()["board"]
        self.assertEqual(result["checkpoint"]["total"],len(result["steps"]))
        self.assertEqual(result["steps"][0],result["checkpoint"]["next"])
        self.assertEqual(result["checkpoint"]["next"],"导入原理图器件和网络")
        self.assertNotEqual(result["approval"],old)
        with self.assertRaises(ValueError):
            self.act("export",approval=old)
        with self.assertRaisesRegex(ValueError,"插件"):
            self.act("export",approval=result["approval"])
        self.run_until_pause(True)
        self.assertEqual(len(checkpoint.listing(self.project)),2)
        self.assertEqual(original,board_checkpoint.load(self.project,key))

    def test_changed_after_preview_and_foreign_project(self):
        self.run_until_pause()
        key = self.restart()
        self.act("project_checkpoint",id=key)
        approval = self.app.state()["board"]["approval"]
        path = self.project/"checkpoints"/(key+".cpb")
        path.write_bytes(path.read_bytes()[:-1])
        engine = Engine(self.app)
        with patch("copperpact.board_native.apply") as native:
            engine._work(dict(action="export",revision=self.app.chat.revision,approval=approval))
            self.assertIn("不完整",engine.state()["error"])
            native.assert_not_called()
        self.act("project_create",name="旁路板")
        with self.assertRaises(ValueError):
            self.act("project_checkpoint",id=key)

    def test_modified_source_cannot_resume(self):
        self.run_until_pause()
        key = self.restart()
        file = self.root/"Circuit/layout.epcb2"
        file.write_bytes(file.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            self.act("project_checkpoint",id=key)
        self.assertEqual(self.app.chat.stage,"start")
