"""Resume native board steps only after a new preview of the verified drawing."""
from dataclasses import dataclass
from pathlib import Path

from . import checkpoint, project_files
from .contract import digest
from .sheet import ensure
from .workspace import run_folder


def _source(saved):
    return dict(run=run_folder(saved["folder"]).name, sha256=saved["sha256"], job=saved["job_sha256"])


class Journal(checkpoint.Storage):
    def __init__(self, project, saved, profile, board_sha256, snapshot=None):
        super().__init__(project, pcb=True)
        self.resume = None
        self.source = _source(saved)
        self.version = project_files.source_version(project,saved) if project else None
        self.profile, self.board_sha256 = profile, board_sha256
        if snapshot:
            ensure(project and snapshot.project == project, "PCB 保存点项目不符")
            fresh = load(project,snapshot.meta["id"])
            ensure(fresh.checksum == snapshot.checksum and fresh.data == snapshot.data and
                   fresh.meta["source"] == self.source and fresh.meta["board"] == board_sha256 and
                   digest(fresh.meta["profile"]) == digest(profile), "PCB 保存点已改变，请重新核对")
            self.resume = fresh.payload(snapshot.actions)

    def save(self, folder, actions, index, state):
        # A dedicated host session without a project still uses the same native controls.
        if self.project:
            self.write(folder,actions,index,state,legacy=False,source=self.source,version=self.version,
                       profile=self.profile,board=self.board_sha256)


@dataclass
class Snapshot:
    project: Path
    meta: dict
    data: dict
    checksum: str
    actions: list | None = None

    def payload(self, actions):
        meta = self.meta
        ensure(actions and digest(actions)==meta["actions"], "PCB 断点计划已变化")
        summary = checkpoint._description([(label,) for label in actions],meta["index"])
        ensure(all(meta[k]==v for k,v in summary.items()), "PCB 断点进度已变化")
        return dict(index=meta["index"],total=len(actions),sha256=meta["sha256"],
                    data=self.data,receipt=meta["receipt"],actions=actions)

    def preview(self, chat):
        project_files.resume(self.project,self.meta["version"],chat)
        ensure(_source(chat.saved)==self.meta["source"], "PCB 保存点与原图身份不符")
        project_files.source_version(self.project,chat.saved)
        chat._board(dict(action="board",profile=self.meta["profile"],native=True),snapshot=self)

    def verify(self, folder, result, board):
        from .board_visual import labels, validate
        ensure(result["board_sha256"]==self.meta["board"], "PCB 计划与断点不符")
        self.actions = labels(board)
        validate(folder, result["source"]["project_sha256"], board, result.get("footprint_silk"),
                 self.payload(self.actions))
        return checkpoint._summary(self.meta)


def load(project, key):
    try:
        meta, data, checksum = checkpoint._read(project,key,pcb=True)
        ensure(isinstance(meta["profile"],dict) and isinstance(meta["receipt"],dict) and
               meta["legacy"] is False and isinstance(meta["source"],dict), "PCB 断点结构错误")
        return Snapshot(project,meta,data,checksum)
    except (OSError, KeyError, IndexError, TypeError, RecursionError) as exc:
        raise ValueError("无法读取 PCB 保存点，请检查项目备份") from exc
