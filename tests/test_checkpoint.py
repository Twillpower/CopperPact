"""A different circuit and a simulated owned window. No editor, example or network."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Thread
from contextlib import contextmanager, chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from copperpact import checkpoint as cp
from copperpact.agent_server import Engine, server
from copperpact.assistant import Conversation
from copperpact.contract import digest
from copperpact.live_control import DrawingControl
from copperpact.project_dialog import ProjectDialog
from copperpact.workspace import files_of, fingerprint
from copperpact.library import EdaError
from copperpact.placement import pins_at
from tests.test_assistant import act, profile, send, symbols, preview


class Checkpoints(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory(dir=Path.cwd()))
        self.enterContext(chdir(root))
        self.app = self.start()
        self.call("project_create",name="隔舱信号")
        self.key=self.app.project["id"]
        self.path=self.app.store.directory(self.key)
        c=Conversation(reports=[symbols()],allow_eda=True,foreground=True)
        send(c)
        act(c,"configure",profile=profile())
        preview(c)
        self.job=c.job
        self.actions,_=cp.plan(c.job)
        self.j=cp.Journal(self.path,cp.context(c))
        self.folder=Path("runs/drawing-control")
        folder=self.folder/"Circuit"
        folder.mkdir(parents=True)
        (folder/"Circuit.eprj3").write_bytes(b"{}")
        (folder/"test.esch2").write_bytes(b"saved")
        self.saved=(files_of(self.folder),fingerprint(self.folder),dict(page="page",ids={}))
        self.j.save(self.folder,c.job,self.actions,1,self.saved)
        self.snap=self.path/"checkpoints"/(self.j.key+".cps")

    @staticmethod
    def start():
        return ProjectDialog(Conversation(allow_eda=True,foreground=True),Path("projects"))

    def call(self,action,**kwargs):
        self.app.advance(dict(action=action,revision=self.app.chat.revision,**kwargs))

    def select(self):
        self.app=self.start()
        self.call("project_open",id=self.key)
        choices=self.app.state()["workspace"]["current"]["checkpoints"]
        self.assertEqual(choices[0]["index"],1)
        self.call("project_checkpoint",id=choices[0]["id"])
        self.assertEqual(self.app.chat.stage,"checkpoint")
        return self.app.state()["approval"]

    def test_restart_and_project_boundary(self):
        with patch("subprocess.Popen",side_effect=AssertionError):
            key=self.select()
            self.assertEqual(self.app.state()["checkpoint"]["next"],self.actions[1][0])
            self.call("project_note",text="调整前先核对端口",kind="principle")
            self.assertNotEqual(self.app.state()["approval"],key)
            with self.assertRaises(ValueError):
                self.call("create",approval=key)
            self.call("project_create",name="其他工程")
            with self.assertRaises(ValueError):
                self.call("project_checkpoint",id=self.j.key)
            with self.assertRaises(ValueError):
                self.call("project_recover",path="any")
            self.assertEqual(cp.load(self.path,self.j.key).data,self.saved[0])

    def test_browser_cannot_drive_the_drawing_or_renew_continuous_run(self):
        with server(Conversation(allow_eda=True,foreground=True),port=0,project_root=self.path.parent) as http:
            worker=Thread(target=http.serve_forever)
            worker.start()
            try:
                local={"Origin":"http://127.0.0.1:"+str(http.server_port)}
                plugin={"X-CopperPact-Client":"eda"}
                sdk={**local,**plugin,"Transfer-Encoding":"chunked"}
                for extra,status in [({},403),({**local,**plugin},403),(plugin,200),
                                     ({**local,"Transfer-Encoding":"chunked"},403),
                                     ({**sdk,"X-CopperPact-Client":"unknown"},403),
                                     ({**sdk,"Sec-Fetch-Site":"same-origin"},403),
                                     ({**sdk,"Origin":"http://invalid.example"},403),(sdk,200)]:
                    headers={"Authorization":"Bearer "+http.key,"Content-Type":"application/json",**extra}
                    conn=HTTPConnection("127.0.0.1",http.server_port,timeout=3)
                    try:
                        data=('{"client":"'+"d"*32+'","page":""}').encode()
                        conn.request("POST","/live",data,headers,encode_chunked="Transfer-Encoding" in extra)
                        self.assertEqual(conn.getresponse().status,status)
                    finally:
                        conn.close()
            finally:
                http.shutdown()
                worker.join(2)

    def test_invalid_or_missing_bytes_cannot_be_resumed(self):
        before=self.snap.read_bytes()
        for raw in (before[:-1],before+b"?",before[:4],before[:-1]+b"?"):
            self.snap.write_bytes(raw)
            with self.assertRaises(ValueError):
                cp.load(self.path,self.j.key)
        for name in ("../test.esch2","//remote/file.esch2","C:alt.esch2","d\\e.esch2",
                     "x/COn.esch2","one//two.esch2","x/evil.js","x/./b.esch2"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                cp._filename(name)

    def test_atomic_checkpoint_failure_preserves_last_saved_hash(self):
        before=self.snap.read_bytes()
        with patch("copperpact.project_store.os.replace",side_effect=OSError),self.assertRaises(OSError):
            self.j.save(self.folder,self.job,self.actions,1,self.saved)
        self.assertEqual(self.snap.read_bytes(),before)
        with self.assertRaises(ValueError):
            self.j.save(self.folder,self.job,self.actions,2,self.saved)
        self.assertEqual(cp.load(self.path,self.j.key).meta["index"],1)

    def test_modified_after_preview_fails_without_starting_editor(self):
        key=self.select()
        self.snap.write_bytes(self.snap.read_bytes()+b"bad")
        with patch("subprocess.Popen",side_effect=AssertionError),DrawingControl().bind(),self.assertRaises(ValueError):
            self.call("create",approval=key)
        self.assertNotEqual(key,self.app.state().get("approval"))
        self.assertEqual(self.app.state()["stage"],"failed")

    def test_controlled_resume_waits_stops_on_failure_and_keeps_new_checkpoint(self):
        approval=self.select()
        engine=Engine(self.app)
        control=engine.control
        control.idle=2
        reader=dict(client="a"*32,page="")
        def wait_for(index):
            end=monotonic()+1.5
            while monotonic()<end:
                state=control.request(reader)
                if state.get("index")==index and not state.get("busy"):
                    return state
                sleep(.005)
            self.fail(str(engine.state().get("error")))
        def command(v,kind):
            return control.request(dict(reader,page=v["page"],command=kind,task=v["task"],seq=v["seq"]))
        written=[]
        @contextmanager
        def opened(project,*,visible):
            self.assertTrue(visible)
            self.assertNotEqual(project.folder.resolve(),self.folder.resolve())
            yield
        def invoke(project,kind,**kw):
            if kind=="focus":
                return dict(page="page",stamp=["page","tab"])
            self.assertEqual(kind,"place")
            written.append(kw["parts"][0]["ref"])
            if len(written)>1:
                raise EdaError("回执中断")
            part=kw["parts"][0]
            shape=self.job["page"]["shapes"][part["code"]]
            (project.path.parent/"test.esch2").write_bytes(b"saved second")
            return dict(page="page",stamp=["page","tab"],ids={part["ref"]:"native-id"},
                        pins={part["ref"]:list(pins_at(part,shape))})
        with (patch("copperpact.library.shutil.which",return_value="fake"),
              patch("copperpact.library.Project.opened",opened),
              patch("copperpact.library.Project.check_host",return_value="mock"),
              patch("copperpact.visual.invoke",invoke),ThreadPoolExecutor(max_workers=1) as pool):
            body=dict(action="create",revision=self.app.chat.revision,approval=approval)
            job=pool.submit(engine._work,body)
            state=wait_for(1)
            self.assertNotIn("undo",state["allowed"])
            self.assertEqual(written,[])
            self.assertEqual(state["completed"],self.actions[0][0])
            command(state,"step")
            step=wait_for(2)
            self.assertEqual(step["completed"],self.actions[1][0])
            command(step,"run")
            job.result(timeout=2)
            self.assertIn("回执中断",control.request(reader)["error"])
            self.assertEqual(len(written),2)
            self.assertEqual(len(control.history()),1)
            self.assertEqual(self.app.chat.stage,"failed")
            self.assertEqual(fingerprint(self.folder),self.saved[1])
            records=cp.listing(self.path)
            self.assertEqual(sorted(r["index"] for r in records),[1,2])
            last=next(x for x in records if x["index"]==2)
            self.assertEqual(cp.load(self.path,last["id"]).data["test.esch2"],b"saved second")
            with self.assertRaises(ValueError):
                self.app.advance(body)
