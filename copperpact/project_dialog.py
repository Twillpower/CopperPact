"""Project selection, short-lived chat sessions and explicit context reuse."""

from secrets import token_hex

from . import board_checkpoint, checkpoint, project_files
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
               "project_attach": (), "project_checkpoint": ("id",), "project_recover": ()}

    def __init__(self, chat, root):
        self.store = ProjectStore(root)
        self.chat = chat
        self.integrated = chat.integrated
        self.project = None
        self.projects = self.store.list()
        self.thread = ""
        self.artifacts = []
        self.checkpoints = []

    def state(self):
        state = self.chat.state()
        project = dict(self.project, artifacts=self.artifacts) if self.project else None
        if project and self.integrated and self.chat.allow_eda:
            project["checkpoints"] = self.checkpoints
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
        self.checkpoints = (checkpoint.listing(self.store.directory(project["id"]))
                            if project and self.integrated and self.chat.allow_eda else [])
        self.projects = self.store.list()
        self.project, self.artifacts = project, drawings
        self.chat = chat or self._new()
        self.thread = token_hex(16) if project else ""

    def _record(self, action, error=None):
        state = self.chat.state()
        state["questions"] = questions(state)
        panel = current.get()
        if action in ("create","export") and panel:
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
            if self.chat.stage=="checkpoint":
                self.chat.view["approval"]=self.chat.checkpoint.approval(self.chat.revision)
            if self.chat.board_checkpoint:
                # A new note changes the context of a pending recovery. Require a fresh preview.
                self.chat.board_request = self.chat.board_checkpoint = None
                self.chat.view.pop("board",None)
                self.chat.note("项目记录已更新，请重新选择 PCB 保存点。")
            return
        self.store.check(identifier, version)
        if action in ("project_checkpoint","project_recover"):
            ensure(self.integrated and self.chat.allow_eda, "请在专业版启用前台绘制")
            folder = self.store.directory(identifier)
            if action=="project_recover":
                path = project_files.pick_index("选择本项目未完成的 Circuit.eprj3，仅核对保存进度")
                if not path:
                    return
                saved = checkpoint.inspect_legacy(folder,path)
            else:
                matches = [row for row in self.checkpoints if row["id"]==body["id"]]
                ensure(len(matches)==1,"请选择当前项目中的断点")
                reader = board_checkpoint if matches[0].get("kind")=="pcb" else checkpoint
                saved = reader.load(folder,body["id"])
            chat = self._new()
            saved.preview(chat)
            self.store.check(identifier,version)
            self._open(self.project,chat)
            return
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
                self.store.check(identifier, version)
            self._open(self.project, chat)
            self._record("resume")
            return

        if self.chat.view.get("board_only") and action in ("board", "board_guide", "export", "process"):
            project_files.check_board_resume(self.store.directory(identifier), self.chat)
        revision = self.chat.revision
        panel = current.get()
        journal = None
        if (action=="create" and panel and not self.chat.pending and self.chat.job and
                self.chat.stage in ("preview","checkpoint")):
            resume = self.chat.checkpoint
            ctx = resume.meta["context"] if resume else checkpoint.context(self.chat)
            journal = checkpoint.Journal(self.store.directory(identifier),ctx,
                                         legacy=bool(resume and resume.meta["legacy"]))
            panel.journal = journal
        if (action=="export" and panel and self.chat.board_request and self.chat.board_request[1] and
                self.chat.view["board"].get("approval")==body.get("approval")):
            journal = board_checkpoint.Journal(self.store.directory(identifier), self.chat.saved,
                                               self.chat.board_request[0],self.chat.view["board"]["board_sha256"],
                                               self.chat.board_checkpoint)
            panel.board_journal = journal
        try:
            self.chat.advance(body)
        except Exception as exc:
            # Rejected/stale requests do not become history. A failed model or drawing
            # may already have consumed authorization. Never replay it while logging.
            if self.chat.revision != revision:
                self._record(action, str(exc)[:400] if isinstance(exc, ValueError) else "任务未完成")
            raise
        finally:
            if journal and journal.written:
                self.checkpoints = checkpoint.listing(journal.project)
        try:
            self._record(action)
            if action=="export" and self.chat.board_archive and journal and journal.written:
                journal.finish()
                self.checkpoints = checkpoint.listing(journal.project)
            if (action == "create" and self.chat.stage == "verified" and self.chat.saved and
                    self.chat.hand is None and self.chat.view.get("output", {}).get("verified") is True):
                folder = self.store.directory(identifier)
                project_files.archive(folder, self.chat)
                self.artifacts = project_files.versions(folder, self.chat.allow_eda)
                if journal:
                    journal.finish()
                    self.checkpoints = checkpoint.listing(folder)
        except (ValueError, OSError) as exc:
            raise ValueError(f"操作已执行，项目归档未完成。请保留现场并核对记录，勿重复执行。{exc}") from exc
