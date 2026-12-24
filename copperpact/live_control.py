"""One authenticated drawing at a time. No editor command is accepted over HTTP."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import secrets
from threading import Condition
from time import monotonic

from .front_panel import Controls

current = ContextVar("live_control", default=None)


class DrawingControl:
    """The worker alone touches LCEDA. A running client must poll at each boundary."""

    def __init__(self, *, idle=600, grace=8):
        self.changed = Condition()
        self.idle, self.grace = idle, grace
        self.task = None
        self._events = []
        self.failure = ""
        self.journal = None

    def stopped(self, error):
        """Keep the terminal status visible to both plugin windows after a failed write."""
        with self.changed:
            self.failure = error
            self.changed.notify_all()

    def history(self):
        """Completed edits from this invocation, retained after the panel closes."""
        with self.changed:
            return [event.copy() for event in self._events]

    @contextmanager
    def bind(self):
        with self.changed:
            if self.task is None:
                self._events.clear()
                self.failure = ""
        token = current.set(self)
        try:
            yield
        finally:
            current.reset(token)
            self.journal = None

    @contextmanager
    def panel(self):
        with self.changed:
            if self.task is not None:
                raise ValueError("已有前台任务")
            if current.get() is not self:
                self._events.clear()
            self.task = secrets.token_hex(16)
            self.seq = 0
            self.state = Controls()
            self.floor = 0
            self.started = monotonic()
            self.elapsed = 0
            self.failure = ""
            self.target = self.page = self.owner = self.command = ""
            self.state.label = "正在打开原理图"
        try:
            yield self
        finally:
            with self.changed:
                self.task = None
                self.changed.notify_all()

    def attach(self, target, page):
        with self.changed:
            self.target, self.page = target, page
            self.seq += 1

    def resume_at(self, index, completed):
        with self.changed:
            self.floor = index
            self.state.completed = completed

    def __call__(self, index, total, label):
        with self.changed:
            state = self.state
            event = state.ready(index, total, label)
            if event:
                self._events.append(event)
                self.elapsed = int(1000*(monotonic()-self.started))
            self.seq += 1
            if state.pending == "run":
                # Run only after a new poll from the window that opted into continuous mode.
                # Lost windows and sleeping clients leave the drawing paused.
                if not self.changed.wait_for(lambda: self.command or state.pending != "run",
                                             timeout=self.grace):
                    state.pending = "pause"
                    self.seq += 1
            if not self.command:
                self.command = state.decide()
            if not self.command and not self.changed.wait_for(lambda: bool(self.command),timeout=self.idle):
                self.command = state.decide("take")
            command, self.command = self.command, ""
            return command

    def _view(self):
        state = self.state
        allowed = state.allowed()
        if state.pending == "run" and not state.busy:
            allowed = {"pause","take"}
            if state.index:
                allowed.add("undo")
        if state.index <= self.floor and not state.busy:
            allowed.discard("undo")
        return dict(task=self.task, seq=self.seq, target=self.target, page=self.page, label=state.label,
                    elapsed_ms=int(1000*(monotonic()-self.started)) if state.busy else self.elapsed,
                    mode=state.mode, completed=state.completed,
                    index=state.index, total=state.total, busy=state.busy, pending=state.pending,
                    closing=state.closing, undoing=state.undoing, allowed=sorted(allowed))

    def request(self, body):
        if (not isinstance(body,dict) or set(body) not in ({"client","page"},{"client","page","task","seq","command"})
                or not isinstance(body["client"],str) or not re.fullmatch("[0-9a-f]{32}",body["client"])
                or not isinstance(body["page"],str) or len(body["page"])>128):
            raise ValueError("控制请求格式错误")
        with self.changed:
            control = "command" in body
            if not self.task:
                if control:
                    raise ValueError("绘制任务已结束")
                return {"error":self.failure} if self.failure else {}
            state = self.state
            if body["page"] and body["page"] != self.page:
                if not self.page and not control:
                    return {}
                raise ValueError("当前图页与待控制的副本不符")
            if control:
                action = body["command"]
                if (type(action) is not str or body["task"]!=self.task or type(body["seq"]) is not int or body["seq"]!=self.seq
                        or action not in self._view()["allowed"]):
                    raise ValueError("控制状态已变化，请按最新进度操作")
                if action == "run":
                    self.owner = body["client"]
                if action == "pause" and not state.busy:
                    state.pending = "pause"
                else:
                    issued = state.decide(action)
                    if issued:
                        self.command = issued
                        self.started = monotonic()
                self.seq += 1
                self.changed.notify_all()
            elif (body["client"] == self.owner and state.pending == "run" and not state.busy):
                self.command = state.decide()
                self.started = monotonic()
                self.seq += 1
                self.changed.notify_all()
            return self._view()
