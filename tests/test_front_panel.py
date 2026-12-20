import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tempfile import TemporaryDirectory

from copperpact.front_panel import Controls
from copperpact.library import EdaError, Project
from copperpact.visual import Takeover, perform, steps


class ControlsTest(unittest.TestCase):
    def test_detach_only_owned_window_on_takeover(self):
        with TemporaryDirectory() as root:
            p = Project.__new__(Project)
            p.path = Path(root).resolve()/"test.eprj3"
            sheet = p.path.parent/"sch"/"page"
            sheet.mkdir(parents=True)
            (sheet/"board.esch2").touch()
            row = dict(origin="cli",headless=False,path=str(p.path))
            with patch.object(p,"sessions",side_effect=[{}, *[{"7":row}]*3]), \
                    patch.object(p,"call",side_effect=[dict(sessionId=7),True,dict(status="closed")]) as call:
                with self.assertRaises(Takeover):
                    with p.opened(visible=True):
                        raise Takeover()
                call.assert_called_with("session","close","--session","7","--destroy","false")
                with self.assertRaises(EdaError):
                    with p.opened(visible=True):
                        self.fail()

    def test_chat_does_not_publish_manual_version(self):
        from copperpact.assistant import Conversation
        from copperpact.agent_server import Engine
        c = Conversation(allow_eda=True,foreground=True)
        with patch.object(c,"_execute",side_effect=Takeover("manual")):
            c._create()
        self.assertTrue(c.state()["manual"])
        self.assertNotIn("output",c.state())
        with self.assertRaises(ValueError):
            Engine(c).image(c.revision)
        with self.assertRaises(ValueError):
            c.advance(dict(action="create",revision=c.revision,approval="old"))

    def test_pause_and_resume_during_native_operation(self):
        c = Controls()
        c.ready(0,3)
        self.assertIsNone(c.decide("finish"))
        self.assertIsNone(c.decide("undo"))
        self.assertEqual(c.decide("run"),"run")
        self.assertIsNone(c.decide("step"))
        self.assertIsNone(c.decide("pause"))
        c.ready(1,3)
        self.assertIsNone(c.decide())
        self.assertEqual(c.decide("step"),"step")
        c.ready(2,3)
        self.assertIsNone(c.decide())
        self.assertEqual(c.decide("run"),"run")
        c.ready(3,3)
        self.assertIsNone(c.decide())
        self.assertEqual(c.decide("finish"),"finish")
        self.assertFalse(c.allowed())

    def test_takeover_has_priority(self):
        c = Controls()
        c.ready(0,2)
        c.decide("run")
        c.decide("undo")
        c.decide("take")
        self.assertFalse(c.allowed())
        c.ready(1,2)
        self.assertEqual(c.decide(),"take")
        self.assertFalse(c.allowed())

    def test_no_double_undo(self):
        c = Controls()
        c.ready(0,1)
        c.decide("step")
        c.decide("undo")
        c.ready(1,1)
        self.assertEqual(c.decide(),"undo")
        self.assertNotIn("undo",c.allowed())
        c.ready(0,1)
        self.assertIsNone(c.decide())

    def test_session_must_match_exact_path_owner_and_visibility(self):
        p = Project.__new__(Project)
        p.sid, p.visible, p.path = "test", True, Path.cwd().resolve()/"owned"
        row = dict(origin="cli",headless=False,path=str(p.path))
        p.sessions = lambda: {"test":row}
        p.guard()
        for fields in (dict(headless=True),dict(headless=0),dict(path=str(p.path.parent)),dict(origin="gui")):
            p.sessions = lambda: {"test":{**row,**fields}}
            with self.assertRaises(EdaError):
                p.guard()


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.opens = [], []
        part = dict(ref="D14",code="x",binding=dict(name="probe"),at=[40,80],rotation=0)
        self.job = dict(name="探头", parts={"sensor":part}, page=dict(frames=[],shapes={"x":dict(pins=[[0,0,"left"]])}))
        self.actions = steps(self.job,[part],[dict(net="FEEDBACK"),dict(net="SENSE")],initial=True)
        self.answers = iter(())
        self.data = {"sheet":b"0"}
        self.p = SimpleNamespace(folder=Path("owned"),opened=self.opened)
        self.fork = SimpleNamespace(folder=Path("fork"),opened=self.opened)
        for key,value in dict(invoke=self.invoke,panel=lambda:nullcontext(self.ask),
                              files_of=lambda _:self.data,restore=self.restore,store=lambda *args:None).items():
            gate = patch("copperpact.visual."+key,value)
            gate.start()
            self.addCleanup(gate.stop)

    @contextmanager
    def opened(self, *, visible):
        self.assertTrue(visible)
        self.opens.append(True)
        yield

    def ask(self,index,total,label):
        self.assertEqual(total,4)
        i,answer = next(self.answers)
        self.assertEqual(i,index)
        if answer == "conflict":
            self.data = {"sheet":b"manual"}
            return "run"
        return answer

    def restore(self,data,sha):
        self.assertEqual(data,{"sheet":b"1"})
        self.data = data
        return self.fork

    def invoke(self,p,kind,**args):
        self.calls.append(kind)
        if kind == "focus":
            return dict(page="one",stamp=["active"])
        self.assertEqual(args["live"],["active"])
        if kind == "check":
            return dict(page="one")
        self.data = {"sheet":str(int(self.data["sheet"])+1).encode()}
        result = dict(page="one",ids=args["ids"],stamp=["active"])
        if kind=="place":
            result.update(ids={"D14":"new"},pins={"D14":[[40,80,"left"]]})
        return result

    def run_plan(self,*answers):
        self.answers = iter(answers)
        return perform(self.p,self.job,self.actions)

    def test_undo_forks_then_resumes(self):
        p,r = self.run_plan((0,"step"),(1,"run"),(2,"undo"),(1,"step"),(2,"run"),(3,"run"),(4,"finish"))
        self.assertIs(p,self.fork)
        self.assertTrue(p.verify_visible)
        self.assertEqual(r,dict(page="one",ids={"D14":"new"}))
        self.assertEqual(self.calls,["focus","connect","place","check","focus","place","connect","connect","check"])

    def test_conflict_invalid_command_and_early_finish_stop(self):
        for choice in ("conflict","finish","unknown","undo"):
            self.calls.clear()
            with self.assertRaises(EdaError):
                self.run_plan((0,choice))
            self.assertEqual(self.calls,["focus"])

    def test_manual_never_requests_next_step(self):
        with self.assertRaises(Takeover):
            self.run_plan((0,"run"),(1,"take"))
        self.assertEqual(self.calls,["focus","connect"])
        self.assertFalse(hasattr(self.p,"verify_visible"))

    def test_changed_active_page_stops_before_write(self):
        with patch("copperpact.visual.invoke",side_effect=[dict(page="one",stamp=["active"]),
                                                           EdaError("图页已切换")]) as command:
            with self.assertRaisesRegex(EdaError,"图页已切换"):
                self.run_plan((0,"step"))
            self.assertEqual(command.call_count,2)
            self.assertEqual(command.call_args.kwargs["live"],["active"])
