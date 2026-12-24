"""Host-picked native project indexes and immutable copies of verified drawings."""

from datetime import datetime, timezone
from hashlib import sha256
from os.path import normcase
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .contract import canonical, decode, digest, fields
from .project_store import check_path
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
            ok = False
            if allow_eda and meta["resumable"] is True:
                run = run_folder(Path("runs") / meta["run"])
                ok = (run / "selection.json").is_file()
            items.append(dict(id=path.name, kind="原理图", name=meta["time"] + " · " + meta["run"],
                              can_resume=ok))
        except (ValueError, OSError):
            items.append(dict(id=path.name, kind="原理图", name="缺少记录或版本异常", can_resume=False))
    return sorted(items, key=lambda item: item["name"], reverse=True)


def resume(folder, identifier, chat):
    meta = _read(folder, identifier)
    ensure(meta["resumable"] is True, "此版本只能查阅，请从可接续的核验版继续")
    root = run_folder(Path("runs") / meta["run"])
    # Revalidate native files, evidence, selection and bindings before replacing the session.
    chat.resume(str(root))
    ensure(chat.stage == "verified" and chat.saved["sha256"] == meta["sha256"] and
           chat.saved["job_sha256"] == meta["job"], "图稿和重开核验记录不相符")
