"""Review the same checkpoint protocol with a simulated native window."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from copperpact.front_panel import Controls
from copperpact.live_control import DrawingControl
from copperpact.visual import Takeover, perform


class StageReviewTests(TestCase):
    def test_pause_mid_operation_keeps_last_checkpoint_and_requires_new_decision(self):
        state = Controls()
        state.ready(0, 2, "first")
        self.assertEqual(state.mode, "stage")
        self.assertEqual(state.decide("run"), "run")
        self.assertEqual(state.mode, "continuous")
        self.assertIsNone(state.decide("pause"))
        self.assertEqual(state.completed, "")
        event = state.ready(1, 2, "second")
        self.assertEqual(state.mode, "stage")
        self.assertEqual(event, dict(event="step", mode="continuous", index=1, total=2, label="first"))
        self.assertEqual(state.completed, "first")
        self.assertIsNone(state.decide())
        self.assertNotIn("finish", state.allowed())
        self.assertEqual(state.decide("step"), "step")
        self.assertEqual(state.ready(2, 2, "review")["mode"], "stage")
        self.assertIsNone(state.decide())
        self.assertEqual(state.completed, "second")
        self.assertEqual(state.allowed(), {"finish", "take", "undo"})

    def test_unexpected_checkpoint_cannot_mark_a_step_completed(self):
        state = Controls()
        state.ready(0, 2, "first")
        state.decide("step")
        for index, total in [(0, 2), (2, 2), (1, 3)]:
            with self.assertRaisesRegex(ValueError, "保存点"):
                state.ready(index, total, "review")
            self.assertEqual(state.completed, "")


class NativeReviewTests(TestCase):
    def setUp(self):
        self.worker = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.c = DrawingControl(idle=2, grace=.15)
        self.reader = dict(client="1"*32, page="")
        self.issuer = dict(client="2"*32, page="")
        self.applied = []
        self.saved = {"page": b"0"}
        self.fail_write = False
        self.job = dict(page=dict(frames=[]))
        self.actions = [(text, "connect", dict(routes=[])) for text in ("连线 N7", "连接 N8")]
        self.base = SimpleNamespace(folder=Path("first"), opened=self.opened)
        self.fork = SimpleNamespace(folder=Path("other"), opened=self.opened)
        for attr, value in dict(invoke=self.invoke, files_of=lambda _:self.saved, restore=self.restore,
                                store=lambda *args:None).items():
            self.enterContext(patch("copperpact.visual."+attr, value))

    @contextmanager
    def opened(self, *, visible):
        self.assertTrue(visible)
        yield

    def invoke(self, project, kind, **kwargs):
        if kind == "check":
            return {}
        if kind == "connect":
            if self.fail_write:
                raise RuntimeError("simulated failure")
            self.applied.append(project.folder.name)
            self.saved = {"page": str(len(self.applied)).encode()}
        return dict(page="sheet", ids={}, stamp=["origin", project.folder.name])

    def restore(self, data, sha):
        self.saved = data
        return self.fork

    def execute(self):
        with self.c.bind():
            return perform(self.base, self.job, self.actions)

    def at(self, index):
        end = monotonic() + 1.5
        while monotonic() < end:
            state = self.c.request(self.reader)
            if state and state["index"] == index and not state["busy"] and state["mode"] == "stage":
                return state
            sleep(.005)
        self.fail(f"未到达保存点 {index}: {state}")

    def send(self, view, action):
        body = dict(self.issuer, page=view["page"], command=action, task=view["task"], seq=view["seq"])
        return self.c.request(body)

    def test_step_undo_redo_and_final_review(self):
        job = self.worker.submit(self.execute)
        before = self.at(0)
        self.assertEqual((before["completed"], before["label"], self.applied), ("", "连线 N7", []))
        self.send(before, "step")
        step = self.at(1)
        self.assertEqual((step["completed"], step["label"]), ("连线 N7", "连接 N8"))
        for _ in range(4):
            self.assertEqual(self.c.request(self.issuer), step)
        self.assertEqual(self.applied, ["first"])
        with self.assertRaises(ValueError):
            self.send(before, "step")
        self.send(step, "undo")
        undone = self.at(0)
        self.assertEqual((undone["completed"], undone["label"]), ("已撤销 · 连线 N7", "连线 N7"))
        self.assertEqual(undone["target"], "other")
        with self.assertRaisesRegex(ValueError, "图页"):
            self.c.request(dict(self.reader, page=step["page"]))
        self.send(undone, "step")
        self.send(self.at(1), "step")
        done = self.at(2)
        self.assertEqual(done["completed"], "连接 N8")
        self.assertFalse(job.done())
        self.send(done, "finish")
        self.assertIs(job.result(timeout=2)[0], self.fork)
        self.assertEqual(self.applied, ["first", "other", "other"])
        log = self.c.history()
        self.assertEqual([(r["event"], r["index"]) for r in log],
                         [("step", 1), ("undo", 0), ("step", 1), ("step", 2)])
        log[0]["label"] = "changed"
        self.assertEqual(self.c.history()[0]["label"], "连线 N7")
        with self.c.bind():
            self.assertEqual(self.c.history(), [])

    def test_lost_continuous_client_pauses_then_hands_over(self):
        job = self.worker.submit(self.execute)
        self.assertEqual(self.send(self.at(0), "run")["mode"], "continuous")
        step = self.at(1)
        self.assertEqual(step["completed"], "连线 N7")
        self.assertEqual(self.c.request(self.issuer)["mode"], "stage")
        self.send(step, "take")
        with self.assertRaises(Takeover):
            job.result(timeout=2)
        self.assertEqual(self.applied, ["first"])
        self.assertEqual(self.c.history()[0]["mode"], "continuous")

    def test_failed_write_is_not_a_completed_step(self):
        self.fail_write = True
        job = self.worker.submit(self.execute)
        self.send(self.at(0), "step")
        with self.assertRaisesRegex(RuntimeError, "simulated failure"):
            job.result(timeout=2)
        self.assertEqual(self.c.request(self.reader), {})
        self.assertEqual(self.c.history(), [])
