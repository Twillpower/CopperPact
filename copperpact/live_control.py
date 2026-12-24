"""One authenticated drawing at a time. No editor command is accepted over HTTP."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import secrets
from threading import Condition, Thread
from time import monotonic

from . import live_dialog
from .contract import fields, string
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
        self.board_journal = self.chat = self.layout = None
        self.board = {}

    def stopped(self, error):
        """Keep the terminal status visible after a failed write."""
        with self.changed:
            self.failure = error
            self.changed.notify_all()

    def history(self):
        """Completed edits from this invocation, retained after the panel closes."""
        with self.changed:
            return [event.copy() for event in self._events]

    @contextmanager
    def bind(self, chat=None, layout=None):
        with self.changed:
            if self.task is None:
                self._events.clear()
                self.failure = ""
                self.chat, self.layout = chat, layout
        token = current.set(self)
        try:
            yield
        finally:
            current.reset(token)
            self.journal = None
            self.board_journal = self.chat = self.layout = None
            self.board = {}

    @contextmanager
    def panel(self, kind="sch"):
        with self.changed:
            if self.task is not None:
                raise ValueError("已有前台任务")
            if current.get() is not self:
                self._events.clear()
            self.task = secrets.token_hex(16)
            self.kind = kind
            self.layout_note = ""
            self.messages = []
            self.answering = False
            self.seq = 0
            self.state = Controls()
            self.floor = 0
            self.started = monotonic()
            self.elapsed = 0
            self.failure = ""
            self.target = self.page = self.owner = self.command = ""
            self.state.label = "正在打开 PCB" if kind=="pcb" else "正在打开原理图"
        try:
            yield self
        finally:
            with self.changed:
                if self.chat and self.messages:
                    if self.answering:
                        self.messages.append(dict(role="assistant",text="绘制会话已结束，未采用迟到的回答。"))
                    self.chat.history.extend(dict(row, live=True) for row in self.messages)
                self.task = None
                self.changed.notify_all()

    def arranged(self, note):
        with self.changed:
            self.layout_note = note or "请将插件和独立绘图窗口并排后审核。"

    def attach(self, target, page):
        if not isinstance(page,str) or not 0<len(page)<=128:
            raise ValueError("无法确认当前绘制图页")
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
                # The owner must acknowledge this particular saved index. An earlier
                # poll may have been delayed while the editor was still writing.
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

    def _view(self, client=None):
        state = self.state
        allowed = state.allowed()
        if state.pending == "run" and not state.busy:
            allowed = {"pause","take"}
            if state.index:
                allowed.add("undo")
        if state.index <= self.floor and not state.busy:
            allowed.discard("undo")
        if not self.page:
            allowed.clear()
        return dict(task=self.task, seq=self.seq, target=self.target, page=self.page, label=state.label,
                    renew=client==self.owner and state.pending=="run" and not state.busy,
                    kind=self.kind, layout=self.layout_note, messages=list(self.messages),
                    answering=self.answering, model_calls=self.chat.remaining if self.chat else 0,
                    elapsed_ms=int(1000*(monotonic()-self.started)) if state.busy else self.elapsed,
                    mode=state.mode, completed=state.completed,
                    index=state.index, total=state.total, busy=state.busy, pending=state.pending,
                    closing=state.closing, undoing=state.undoing, allowed=sorted(allowed))

    def discuss(self, body):
        fields(body, ("client","page","task","seq","text","model"))
        string(body["text"], 1000)
        with self.changed:
            if (not self.task or not self.chat or self.state.closing or self.state.pending=="take" or
                    self.answering or len(self.messages)>=100 or body["task"]!=self.task or
                    type(body["seq"]) is not int or body["seq"]!=self.seq or
                    body["page"]!=self.page or not self.page or
                    type(body["client"]) is not str or not re.fullmatch("[a-f0-9]{32}",body["client"]) or
                    body["model"] not in ("local","codex")):
                raise ValueError("绘制状态已变化、正在回答或已达本轮问答上限，请核对当前图页")
            remote = body["model"]=="codex"
            if remote and self.chat.remaining<=0:
                raise ValueError("未授权模型或已到调用上限")
            data = live_dialog.context(self.chat, self.board, self.kind, self.state, body["text"])
            self.messages.append(dict(role="user",text=data["question"]))
            self.seq += 1
            if remote:
                self.chat.remaining -= 1
                self.answering = True
                Thread(target=self._answer,args=(self.task,data),daemon=True).start()
            else:
                self.messages.append(dict(role="assistant",text=live_dialog.local(data)))
            return self._view(body["client"])

    def _answer(self, task, data):
        # The model may be slow. It never holds a drawing lock or receives command capabilities.
        try:
            reply = live_dialog.model(data)
        except Exception:
            reply = "模型未返回有效回答，未自动重试。绘制仍按已确认清单进行。"
        with self.changed:
            if task == self.task:
                self.messages.append(dict(role="assistant",text=reply))
                self.answering = False
                self.changed.notify_all()

    def request(self, body):
        if (not isinstance(body,dict) or set(body) not in (
                {"client","page"},{"client","page","task","seq"},{"client","page","task","seq","command"})
                or not isinstance(body["client"],str) or not re.fullmatch("[0-9a-f]{32}",body["client"])
                or not isinstance(body["page"],str) or len(body["page"])>128):
            raise ValueError("控制请求格式错误")
        with self.changed:
            control = "task" in body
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
                if (not body["page"] or body["task"]!=self.task or type(body["seq"]) is not int
                        or body["seq"]!=self.seq):
                    raise ValueError("控制状态已变化，请按最新进度操作")
            if "command" in body:
                action = body["command"]
                if type(action) is not str or action not in self._view()["allowed"]:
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
            elif control:
                if not self._view(body["client"])["renew"]:
                    raise ValueError("仅连续绘制发起窗口可确认当前保存点")
                self.command = state.decide()
                self.started = monotonic()
                self.seq += 1
                self.changed.notify_all()
            return self._view(body["client"])
