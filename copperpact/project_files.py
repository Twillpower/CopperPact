"""Host-picked native project indexes and immutable copies of verified drawings."""

from datetime import datetime, timezone
from hashlib import sha256
from os.path import normcase
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .contract import canonical, decode, digest, fields
from .project_store import ProjectStore, _verification, check_path
from .sheet import ensure
from .workspace import files_of, run_folder


def pick_index(title="只读关联本机专业版工程"):
    """The browser cannot provide a filesystem path."""
    try:
        import tkinter as tk
        from tkinter.filedialog import askopenfilename
    except ImportError as exc:
        raise ValueError("选择本机工程需要安装带 Tk 的 Python。") from exc
    try:
        root = tk.Tk()
        try:
            root.withdraw()
            root.attributes("-topmost", True)
            return askopenfilename(parent=root, title=title,
                                   filetypes=[("专业版工程索引", "*.eprj3")])
        finally:
            root.destroy()
    except tk.TclError as exc:
        raise ValueError("无法打开本机工程选择窗口，请检查桌面和 Tk。") from exc


def link_index(store, selected):
    path = Path(selected)
    ensure(path.is_absolute() and not path.drive.startswith("\\\\") and path.suffix.lower() == ".eprj3",
           "请选择本机 .eprj3 文件")
    check_path(path, limit=8_000_000)
    raw = path.read_bytes()
    index = decode(raw.decode("utf-8-sig"))
    profile = index.get("profile")
    ensure(index.get("format") == "folder" and isinstance(profile, dict) and
           all(isinstance(profile.get(k), dict) for k in ("schematics", "sheets", "pcbs")),
           "需要文件夹格式的专业版工程索引")
    # Do not follow links in the index or read unrelated files beside it.
    fingerprint = sha256(raw).hexdigest()
    for item in store.list():
        if item["source_id"] == digest(normcase(str(path))) and item["source_sha256"] == fingerprint:
            return store.load(item["id"])
    project = store.create(path.stem, source=path,
                           source_info=dict(pages=len(profile["sheets"]), pcbs=len(profile["pcbs"])))
    ensure(project["source_sha256"] == fingerprint, "关联过程中工程已更改，请重新选择工程")
    return project


def load_verified(selected, chat):
    path = Path(selected)
    ensure(path.is_absolute() and not path.drive.startswith("\\\\") and
           path.parts[-2:] == ("Circuit", "Circuit.eprj3"), "请选择本机核验版中的 Circuit.eprj3")
    root = run_folder(path.parent.parent)
    check_path(path)
    ensure(root / "Circuit" / "Circuit.eprj3" == path.resolve(strict=True), "请选择原核验目录")
    chat.resume(str(root))
    ensure(chat.stage == "verified" and chat.saved and run_folder(chat.saved["folder"]) == root,
           "核验记录与所选工程不符")


def archive(folder, chat):
    """Keep the deliverable under the project. Preserve the evidence at its original location."""
    saved = chat.saved
    root = run_folder(saved["folder"])
    data = files_of(root)
    ensure(digest({k: sha256(v).hexdigest() for k, v in data.items()}) == saved["sha256"],
           "核验后工程有变化，未收录到项目")
    meta = dict(project=folder.name, run=root.name, sha256=saved["sha256"], job=saved["job_sha256"],
                resumable=bool(chat.automatic and "manual" in chat.view.get("study", {}) and
                               not chat.view.get("filter_result")),
                time=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
    destination = folder / "drawings"
    destination.mkdir(exist_ok=True)
    check_path(destination, folder=True)
    with TemporaryDirectory(dir=destination) as scratch:
        stage = Path(scratch)
        for name, raw in data.items():
            target = stage / "Circuit" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(raw)
        (stage / "version.json").write_text(canonical(meta), encoding="utf8")
        # Keep room for native page names on hosts with short Windows path limits.
        stage.rename(destination / digest(meta)[:32])


def _read(folder, identifier):
    ensure(isinstance(identifier, str) and re.fullmatch("[0-9a-f]{32}", identifier), "图稿编号无效")
    root = folder / "drawings" / identifier
    check_path(root, folder=True)
    path = root / "version.json"
    check_path(path, limit=2048)
    meta = decode(path.read_text("utf8"))
    fields(meta, ("project", "run", "sha256", "job", "time", "resumable"))
    ensure(meta["project"] == folder.name and digest(meta)[:32] == identifier and
           all(isinstance(meta[k], str) for k in ("run", "sha256", "job", "time")) and
           re.fullmatch("drawing-[a-z0-9_-]+", meta["run"]), "图稿与项目不相符")
    return meta


def source_version(folder, saved):
    """Bind a staged board to a drawing in this notebook, never a client-supplied path."""
    origin = run_folder(saved["folder"]).name
    for row in versions(folder, True):
        if row["can_resume"]:
            meta = _read(folder, row["id"])
            if (meta["run"],meta["sha256"],meta["job"]) == (origin,saved["sha256"],saved["job_sha256"]):
                _check_copy(folder/"drawings"/row["id"]/"Circuit", files_of(saved["folder"]))
                return row["id"]
    raise ValueError("当前项目缺少可接续的原理图核验版，请先检查工程归档")


def _board_candidate(root):
    # A directory, dangling link or unreadable selection record is not an absent one.
    try:
        (root / "selection.json").lstat()
    except FileNotFoundError:
        for name in ("drawing.json", "report.json", "receipt.json", "observed.json", "sheet.png"):
            check_path(root / name)
        return True
    return False


def versions(folder, allow_eda):
    root = folder / "drawings"
    if not root.exists():
        return []
    check_path(root, folder=True)
    items = []
    for path in root.iterdir():
        if not re.fullmatch("[0-9a-f]{32}", path.name):
            continue
        try:
            meta = _read(folder, path.name)
            ok = board_only = False
            if allow_eda:
                run = run_folder(Path("runs") / meta["run"])
                if meta["resumable"] is True:
                    ok = (run / "selection.json").is_file()
                elif meta["resumable"] is False:
                    board_only = _board_candidate(run)
            name = meta["time"] + " · " + meta["run"] + (" · 仅接续 PCB" if board_only else "")
            items.append(dict(id=path.name, kind="原理图", name=name, can_resume=ok or board_only))
        except (ValueError, OSError):
            items.append(dict(id=path.name, kind="原理图", name="缺少记录或版本异常", can_resume=False))
    return sorted(items, key=lambda item: item["name"], reverse=True)


def _check_copy(archive, files):
    """Compare every archived file to its closed original without following links."""
    def visit(path):
        check_path(path, folder=True)
        for item in path.iterdir():
            if item.is_dir():
                visit(item)
            else:
                name = item.relative_to(archive).as_posix()
                ensure(name in files, "图稿副本含额外文件")
                raw = files.pop(name)
                check_path(item, limit=len(raw))
                ensure(item.read_bytes() == raw, "图稿副本与原工程不符")

    visit(archive)
    ensure(not files, "图稿副本缺少原工程文件")


def _board_evidence(folder, identifier, meta):
    from .checkpoint import _reference
    from .revision import _evidence
    root = run_folder(Path("runs") / meta["run"])
    ensure(meta["resumable"] is False and _board_candidate(root), "不能绕过选型记录接续 PCB")
    # Use the same receipt, PNG, independent pin, identity and DRC checks as snapshot().
    job, obs, _, report = _evidence(root)
    files = files_of(root)
    sha = digest({k: sha256(v).hexdigest() for k, v in files.items()})
    ensure(sha == meta["sha256"] == report.get("project_sha256") and
           digest(job) == meta["job"] == report.get("input_sha256") and
           report.get("observation_identity") == "matched" and report.get("release_allowed") is False and
           report.get("preview_sha256") and report.get("receipt_sha256") and
           isinstance(report.get("bridge"), str) and report["bridge"] and
           isinstance(report.get("folder"), str) and Path(report["folder"]) == root,
           "缺少完整的原工程重开报告或摘要不符")
    _check_copy(folder / "drawings" / identifier / "Circuit", files)
    # Both the original independent pin reference and a completed drawing must
    # belong to this notebook. A copied archive index alone cannot establish that.
    source = _reference(folder, job)
    data = ProjectStore(folder.parent)._read(folder)
    proof = _verification(dict(stage="verified", output=dict(verified=True, folder=report["folder"],
                                                             sha256=sha)), "create")
    ensure(any(event["action"] == "原理图" and not event["error"] and proof in event["verification"]
               for thread in data["threads"] for event in thread["events"]), "本项目缺少原工程核验记录")
    return job, obs, report, source


def check_board_resume(folder, chat):
    identifier, expected = chat.saved["board_origin"]
    meta = _read(folder, identifier)
    _, _, report, _ = _board_evidence(folder, identifier, meta)
    ensure(digest(report) == expected, "接续后原核验报告发生变化")


def resume(folder, identifier, chat):
    meta = _read(folder, identifier)
    if meta["resumable"] is False:
        from .assistant import preview_sheet
        ensure(chat.stage == "start" and not chat.profile and not chat.reports and chat.allow_eda,
               "接续 PCB 需要启用 EDA 并使用空白会话")
        job, obs, report, source = _board_evidence(folder, identifier, meta)
        preview = preview_sheet(job, source, observed=obs)
        chat.project = job["project_id"]
        chat.view = dict(board_only=True, preview=preview)
        chat._verified(report, job)
        chat.saved["board_origin"] = identifier, digest(report)
        chat.note("已重新核对项目中的原理图。缺少历史选型原件，仅可接续 PCB。请重新预览并单独确认写板。")
        return
    ensure(meta["resumable"] is True, "此版本只能查阅，请从可接续的核验版继续")
    root = run_folder(Path("runs") / meta["run"])
    # Revalidate native files, evidence, selection and bindings before replacing the session.
    chat.resume(str(root))
    ensure(chat.stage == "verified" and chat.saved["sha256"] == meta["sha256"] and
           chat.saved["job_sha256"] == meta["job"], "图稿和重开核验记录不相符")
