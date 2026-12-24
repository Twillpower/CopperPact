"""Project selection, short-lived chat sessions and explicit context reuse."""

from secrets import token_hex

from . import project_files
from .assistant import Conversation
from .contract import fields
from .live_control import current
from .project_questions import questions
from .project_store import ProjectStore
from .sheet import ensure


class ProjectDialog:
    """Only the engine worker changes projects. Readers see the last complete snapshot."""

    actions = {"project_create": ("name",), "project_open": ("id",), "project_import": (),
               "project_leave": (), "project_note": ("kind", "text"), "project_resume": ("id",),
               "project_attach": ()}

    def __init__(self, chat, root):
        self.store = ProjectStore(root)
        self.chat = chat
        self.integrated = chat.integrated
        self.project = None
        self.projects = self.store.list()
        self.thread = ""
        self.artifacts = []

    def state(self):
        state = self.chat.state()
        project = dict(self.project, artifacts=self.artifacts) if self.project else None
        state["workspace"] = dict(current=project, projects=self.projects, thread=self.thread,
                                  questions=questions(state), carried=[], needs_review=False)
        return state

    def _new(self):
        # Capabilities and remaining model quota belong to the service. Plans, grants,
        # conversation identifiers and proposed edits belong to one session only.
        old = self.chat
        return Conversation(allow_eda=old.allow_eda, model_calls=old.remaining, online=old.online,
                            foreground=old.foreground, integrated=old.integrated,
                            ngspice=old.ngspice, pspice_cmd=old.pspice_cmd, ti_assets=old.ti_assets)

    def _open(self, project, chat=None):
        drawings = (project_files.versions(self.store.directory(project["id"]), self.chat.allow_eda)
                    if project else [])
        self.projects = self.store.list()
        self.project, self.artifacts = project, drawings
        self.chat = chat or self._new()
        self.thread = token_hex(16) if project else ""

    def _record(self, action, error=None):
        state = self.chat.state()
        state["questions"] = questions(state)
        panel = current.get()
        if action == "create" and panel:
            state["drawing_steps"] = panel.history()
        self.project = self.store.record(self.project["id"], self.thread, state, action, error,
                                         expected_version=self.project["version"])

    def advance(self, body):
        action = body.get("action")
        ensure(type(action) is str and body.get("revision") == self.chat.revision,
               "项目或对话已变化，请刷新后重新核对")
        if action in self.actions or action == "reset":
            args = self.actions.get(action, ())
            if action == "project_note" and "replaces" in body:
                args += ("replaces",)
            fields(body, ("action", "revision", *args))
        if action == "project_leave":
            self._open(None)
            return
        if action == "project_open":
            self._open(self.store.load(body["id"]))
            return
        if action == "project_create":
            self._open(self.store.create(body["name"]))
            return
        if action == "project_import":
            path = project_files.pick_index()
            if path:
                self._open(project_files.link_index(self.store, path))
            return
        ensure(self.project, "请先选择或新建项目。如未看到项目入口，请升级铜契扩展。")
        identifier, version = self.project["id"], self.project["version"]
        if action == "reset":
            self._open(self.store.load(identifier))
            return
        if action == "project_note":
            self.project = self.store.note(identifier, body["kind"], body["text"],
                                           expected_version=version, replaces=body.get("replaces"))
            self.chat.revision = token_hex(16)
            return
        self.store.check(identifier, version)
        if action in ("project_resume", "project_attach"):
            chat = self._new()
            folder = self.store.directory(identifier)
            if action == "project_attach":
                ensure(chat.allow_eda, "接续工程需要启用 EDA")
                path = project_files.pick_index("选择本机已核验工程，导入副本并继续")
                if not path:
                    return
                project_files.load_verified(path, chat)
                self.store.check(identifier, version)
                project_files.archive(folder, chat)
            else:
                ensure(any(item["id"] == body["id"] and item["can_resume"] for item in self.artifacts),
                       "请选择当前项目内可接续的图稿")
                project_files.resume(folder, body["id"], chat)
            self._open(self.project, chat)
            self._record("resume")
            return

        revision = self.chat.revision
        try:
            self.chat.advance(body)
        except Exception as exc:
            # Rejected/stale requests do not become history. A failed model or drawing
            # may already have consumed authorization. Never replay it while logging.
            if self.chat.revision != revision:
                self._record(action, str(exc)[:400] if isinstance(exc, ValueError) else "任务未完成")
            raise
        try:
            self._record(action)
            if (action == "create" and self.chat.stage == "verified" and self.chat.saved and
                    self.chat.hand is None and self.chat.view.get("output", {}).get("verified") is True):
                folder = self.store.directory(identifier)
                project_files.archive(folder, self.chat)
                self.artifacts = project_files.versions(folder, self.chat.allow_eda)
        except (ValueError, OSError) as exc:
            raise ValueError(f"操作已执行，项目归档未完成。请保留现场并核对记录，勿重复执行。{exc}") from exc
