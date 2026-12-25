"""Project notebooks. Only explicitly authored text is reusable as context."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import stat
from tempfile import NamedTemporaryFile

from .contract import canonical, decode, digest, fields, string


_SCHEMA = "copperpact.project.v1"
_ID = re.compile("[0-9a-f]{32}")
_LIMIT = 8_000_000
_TOPICS = {
    "requirement": ("01-requirements", "需求与约束"),
    "decision": ("02-selection", "选型与依据"),
    "principle": ("03-principles", "设计原则"),
    "question": ("04-questions", "待确认问题"),
    "verification": ("05-verification", "绘制与工程核验"),
}
_ACTION = {"send": "设计对话", "lookup": "查库", "configure": "工程约束", "create": "原理图",
           "board": "板级规划", "board_guide": "PCB 规划对话", "export": "导出", "process": "工艺复核", "resume": "接续工程"}
_SECRET = re.compile(r"配对码\s*[:：=]?\s*\S+|(?:pairing[_ -]?(?:code|key)|bearer|api[_ -]?key|approval|token)"
                     r"""["']?\s*[:：= ]\s*\S+|(?:本次确认|确认摘要|授权摘要)\s*[:：]?\s*[0-9a-f]{12,96}""", re.I)
_CREDENTIAL = re.compile(r"(?<![\w-])(?:[\w-]{32}|[0-9a-fA-F]{64}|[0-9a-fA-F]{96})(?![\w-])", re.ASCII)
_PREFIX = re.compile(r"^\s*(?:[-*]\s*)?(设计原则|选型依据|选型决定|约束|需求)(?:\s|[:：])")
_KIND = {"设计原则": "principle", "选型依据": "decision", "选型决定": "decision"}


def _require(ok, message="项目记录无效，请检查目录和备份"):
    if not ok:
        raise ValueError(message)


def _id():
    return secrets.token_hex(16)


def _time():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _text(value):
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return _SECRET.sub("〔已隐藏〕", text)


def _message(value):
    # Pasted pairing codes and approvals can occur without a label in free text.
    # Keep the separately sourced engineering checksums in the evidence section.
    return _CREDENTIAL.sub("〔已隐藏〕", _text(value))


def _classify(message):
    """Only the user can explicitly mark a decision or a principle."""
    if not any(_PREFIX.match(line) for line in message.splitlines()):
        yield "requirement", message
        return
    for line in message.splitlines():
        line = line.strip()
        if not line:
            continue
        match = _PREFIX.match(line)
        label = match.group(1) if match else ""
        yield _KIND.get(label, "requirement"), line


def _question(q):
    text = _message(q["text"])
    choices = "、".join(_message(choice) for choice in q.get("options", []))
    return f"{text}（可选 · {choices}，也可自行填写）" if choices else text


def _md(value):
    # Store untrusted inputs as literal text. In particular, a received image
    # link must not initiate a network request in a Markdown viewer.
    value = " ".join(str(value).splitlines())
    return re.sub(r"([\\`*_{\}\[\]()<>!|#~])", r"\\\1", value)


def _paragraph(value):
    return "  \n".join(_md(line.strip()) for line in value.splitlines())


def _selection(state):
    """Whitelisted facts, never the model response, approval or host receipt."""
    lines = []
    for module, name in (state.get("selected") or {}).items():
        if isinstance(name, str):
            lines.append(f"{module} · {name}")
    preview, study = state.get("preview") or {}, state.get("study") or {}
    for part in preview.get("parts", []):
        items = part.get("pins", [])
        numbered = items.items() if isinstance(items, dict) else enumerate(items, 1)
        pins = "、".join(f"{i} → {net or 'NC'}" for i, net in numbered)
        lines.append(f"{part['ref']} · {part['name']} · {part['code']} · {pins}")
    if isinstance(preview.get("source"), str):
        lines.append("逐脚依据 · " + preview["source"])
    docs = study.get("documents")
    sources = list(docs.items()) if isinstance(docs, dict) else []
    manual = study.get("manual")
    if isinstance(manual, dict):
        sources.append(("手册", manual))
        sources.extend((k, item) for k, item in manual.items() if isinstance(item, dict) and "edition" in item)
    for label, doc in sources:
        if isinstance(doc, dict):
            info = [doc[k] for k in ("mpn", "edition", "status", "url") if isinstance(doc.get(k), str)]
            if info:
                lines.append(f"{label} · " + " · ".join(info))
    if isinstance(study.get("basis"), dict):
        for module, reason in study["basis"].items():
            if isinstance(reason, str):
                current = study.get("allocations_ma", {}).get(module)
                budget = f" · 分配 {current} mA" if current is not None else ""
                lines.append(f"{module}{budget} · {reason}")
    for key in ("basis", "assumptions"):
        if isinstance(study.get(key), str):
            lines.append(study[key])
    return [_text(line) for line in lines]


def _verification(state, action):
    output, board = state.get("output") or {}, state.get("board") or {}
    if action in ("create", "resume") and output.get("folder"):
        good = state.get("stage") == "verified" and output.get("verified") is True
        result = "重开核验通过" if good else "未通过核验"
        return _text(f"原理图 · {result} · {output['folder']} · {output.get('sha256', '')}")
    if action == "export" and board.get("package"):
        native = board.get("mode") == "eda" and board.get("native") is True and board.get("pcb")
        return _text(("原生板评审包" if native else "离线评审包") + " · " + board["package"])
    return ""


def _knowledge(data):
    entries = data["entries"]
    replaced = {entry["replaces"] for entry in entries}
    return [{key: row[key] for key in ("id", "text", "kind")} for row in entries
            if row["id"] not in replaced and row["kind"] != "question" and "〔已隐藏〕" not in row["text"]]


def _documents(data):
    title = _md(data["name"])
    index = [f"# {title}", "", f"第 {data['version']} 版 · {data['updated']}"]
    if data["source"]:
        index.extend(["", "关联原件 · " + _md(data["source"]), "", "文件 SHA-256 · " + data["source_sha256"]])
        if info := data["source_info"]:
            index.extend(["", f"关联时 · 原理图 {info['pages']} 页 · PCB {info['pcbs']} 块"])
    index.extend(["", "项目正文由设计助手生成。请在项目中补充或更正笔记，手工资料另存。",
                  "记录只供查阅，重新查库和绘图均需本次授权。", "", "## 项目文档", ""])
    sections, documents = {}, []
    for kind, (slug, heading) in _TOPICS.items():
        path = f"docs/{slug}.md"
        index.append(f"- [{heading}]({path})")
        sections[kind] = [f"# {heading}", "", f"[{title}](../README.md)"]
    index.extend(["", "## 历次对话", ""])
    numbers = {row["id"]: n for n, row in enumerate(data["entries"], 1)}
    obsolete = {row["replaces"]: numbers[row["id"]] for row in data["entries"] if row["replaces"]}
    for n, row in enumerate(data["entries"], 1):
        source = "用户笔记"
        if thread := row["thread"]:
            source = f"[对话 {thread} 原话](../conversations/{thread:04d}.md)"
        if row["replaces"]:
            source += f" · 更正记录 {numbers[row['replaces']]}"
        if row["id"] in obsolete:
            source += f" · 已更正，见记录 {obsolete[row['id']]}"
        sections[row["kind"]].extend(["", f"## 记录 {n} · {source}", "", row["at"], "", _paragraph(row["text"])])
    logs = []
    for i, thread in enumerate(data["threads"], 1):
        link = f"conversations/{i:04d}.md"
        label = f"对话 {i} · {thread['at']}"
        index.append(f"- [{label}]({link})")
        lines = [f"# {label}", "", f"[{title}](../README.md)"]
        for j, event in enumerate(thread["events"], 1):
            ref = f"对话 {i} · 第 {j} 步"
            lines.extend(["", f"## {j} · {event['action']} · {event['at']}", ""])
            for role, message in event["messages"]:
                lines.extend([f"**{role}**", "", _paragraph(message), ""])
            for k in ("decision", "verification", "questions"):
                if event[k]:
                    if k != "questions" or j == len(thread["events"]):
                        target = sections["question" if k == "questions" else k]
                        target.extend(["", f"## [{ref}](../{link}) · {event['action']}", ""])
                        target.extend("- " + _md(item) for item in event[k])
                    lines.extend("- " + _md(item) for item in event[k])
            if event["error"]:
                lines.extend(["", "未完成 · " + _md(event["error"])])
                if j == len(thread["events"]):
                    sections["question"].extend(["", f"- [{ref}](../{link}) · 未完成 · " + _md(event["error"])])
        logs.append((link, label, lines))
    if not logs:
        index.append("尚无对话。")
    pages = [("README.md", "项目目录", index)]
    for kind, (slug, heading) in _TOPICS.items():
        lines = sections[kind]
        if len(lines) == 3:
            lines.extend(["", "暂无记录。"])
        pages.append((f"docs/{slug}.md", heading, lines))
    for path, heading, lines in pages + logs:
        documents.append(dict(title=heading, path=path, content="\n".join(lines).rstrip() + "\n"))
    return documents


def check_path(path, *, folder=False, limit=None):
    """Accept an existing absolute local path, without links or redirections."""
    _require(path.is_absolute() and not path.drive.startswith("\\\\"), "需要本机绝对路径")
    info = path.lstat()
    _require(not stat.S_ISLNK(info.st_mode)
             and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
             and path.resolve(strict=True) == path
             and (stat.S_ISDIR(info.st_mode) if folder else
                  stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                  (limit is None or info.st_size <= limit)),
             "项目需要独立的本地普通目录或文件")


def _replace(path, raw):
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


@contextmanager
def _lock(folder):
    lock = folder / ".writing"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        raise ValueError("项目正在写入，请稍后刷新。若曾意外退出，请先核对项目备份。") from None
    try:
        yield
    finally:
        lock.unlink()


def _files(data):
    if data is None:
        return {}
    docs = {d["path"]: d["content"].encode("utf8") for d in _documents(data)}
    raw = canonical(dict(data, checksum=digest(data))).encode("utf8")
    _require(len(raw) <= _LIMIT and all(len(v) <= _LIMIT for v in docs.values()), "项目文档超过本地大小限制")
    docs["project.json"] = raw
    return docs


def _check_files(folder, old, names):
    # A manually edited file is never an executable input or silently replaced.
    for name in ("docs", "conversations"):
        path = folder / name
        if not old:
            path.mkdir()
        check_path(path, folder=True)
    for name in names:
        path = folder / name
        if path.exists() or path.is_symlink():
            check_path(path, limit=_LIMIT)
            _require(path.read_bytes() == old.get(name), f"{name} 已在外部更改，请先备份并核对")
        else:
            _require(name not in old, f"{name} 缺失，请先恢复项目文件")


def _publish(folder, before, after):
    # Check every generated file before modifying any. Keep the manifest last.
    _validate(after)
    old, new = _files(before), _files(after)
    _check_files(folder, old, new)
    written = []
    try:
        for name, body in new.items():
            if body != old.get(name):
                _replace(folder / name, body)
                written.append(name)
    except OSError:
        for name in reversed(written):
            if name in old:
                _replace(folder / name, old[name])
            else:
                (folder / name).unlink()
        raise


def _validate(data):
    """The checksum detects corruption. A valid checksum does not grant trust."""
    string(data["name"], 100)
    string(data["updated"], 64)
    if data["source"] is None:
        _require(data["source_sha256"] is None and data["source_info"] is None and data["source_id"] is None)
    else:
        string(data["source"], 255)
        _require(re.fullmatch(r"[0-9a-f]{64}", data["source_sha256"]))
        _require(re.fullmatch(r"[0-9a-f]{64}", data["source_id"]))
    if data["source_info"] is not None:
        fields(data["source_info"], ("pages", "pcbs"))
        _require(all(type(n) is int and n >= 0 for n in data["source_info"].values()))
    _require(type(data["entries"]) is list and type(data["threads"]) is list)
    active, seen = set(), set()
    for row in data["entries"]:
        fields(row, ("id", "kind", "text", "at", "thread", "replaces"))
        _require(_ID.fullmatch(row["id"]) and row["id"] not in seen and
                 row["kind"] in _TOPICS and row["kind"] != "verification")
        string(row["text"], 2000)
        string(row["at"], 64)
        if row["thread"] is not None:
            _require(type(row["thread"]) is int and 1 <= row["thread"] <= len(data["threads"]))
        if row["replaces"] is not None:
            _require(row["replaces"] in active)
            active.remove(row["replaces"])
        active.add(row["id"])
        seen.add(row["id"])
    for thread in data["threads"]:
        fields(thread, ("key", "at", "events"))
        _require(re.fullmatch(r"[0-9a-f]{64}", thread["key"]) and type(thread["events"]) is list)
        string(thread["at"], 64)
        for event in thread["events"]:
            fields(event, ("action", "at", "messages", "decision", "verification", "questions", "error"))
            _require(event["action"] in _ACTION.values() or event["action"] == "项目活动")
            string(event["at"], 64)
            _require(type(event["error"]) is str and type(event["messages"]) is list)
            for role, text in event["messages"]:
                _require(role in ("用户", "助手") and type(text) is str)
            for field in ("decision", "verification", "questions"):
                _require(type(event[field]) is list and all(type(s) is str for s in event[field]))


class ProjectStore:
    """A private library of independent projects under one server-supplied root."""

    def __init__(self, root):
        self.root = Path(root).absolute()

    def _root(self):
        # Never create missing descendants through a link or directory junction.
        _require(not self.root.drive.startswith("\\\\") and self.root.resolve() == self.root,
                 "项目根目录不得重定向")
        self.root.mkdir(parents=True, exist_ok=True)
        check_path(self.root, folder=True)
        return self.root

    def directory(self, id):
        _require(isinstance(id, str) and _ID.fullmatch(id), "项目编号无效")
        path = self._root() / id
        check_path(path, folder=True)
        return path

    def _read(self, folder, expected_version=None):
        path = folder / "project.json"
        check_path(path, limit=_LIMIT)
        try:
            obj = decode(path.read_text(encoding="utf8"))
            fields(obj, ("schema", "checksum", "id", "name", "source", "source_sha256", "source_info", "source_id",
                         "updated", "version", "entries", "threads"))
            checksum = obj.pop("checksum")
            _require(obj["schema"] == _SCHEMA and obj["id"] == folder.name and
                     type(obj["version"]) is int and obj["version"] > 0 and digest(obj) == checksum)
            _validate(obj)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("项目记录损坏或不属于此目录，请从备份恢复") from exc
        _require(expected_version is None or type(expected_version) is int and
                 expected_version == obj["version"], "项目已更新，请刷新后重新核对")
        return obj

    def _view(self, data, *, brief=False):
        result = {k: data[k] for k in ("id", "name", "source", "source_sha256", "source_info", "source_id",
                                       "updated", "version")}
        result["folder"] = str(self.root / data["id"])
        if not brief:
            result.update(documents=_documents(data), knowledge=_knowledge(data))
        return result

    def list(self):
        projects = []
        for folder in self._root().iterdir():
            if _ID.fullmatch(folder.name):
                try:
                    projects.append(self._view(self._read(self.directory(folder.name)), brief=True))
                except (ValueError, OSError):
                    # One malformed project must not hide other recoverable projects.
                    continue
        return sorted(projects, key=lambda p: (p["updated"], p["id"]), reverse=True)

    def load(self, id):
        return self._view(self._read(self.directory(id)))

    def check(self, id, expected_version):
        """Preflight external work. The actual write checks again under lock."""
        folder = self.directory(id)
        with _lock(folder):
            data = self._read(folder, expected_version)
            old = _files(data)
            following = f"conversations/{len(data['threads']) + 1:04d}.md"
            _check_files(folder, old, [*old, following])

    def create(self, name, *, source=None, source_info=None):
        string(name, 100)
        name = name.strip()
        _require(name not in (".", "..") and not re.search(r'[\\/:*?"<>|\r\n\t]', name),
                 "项目名需要单行文字，不能包含路径或文件名保留字符")
        filename = fingerprint = source_id = None
        if source_info is not None:
            fields(source_info, ("pages", "pcbs"))
            _require(source is not None and all(type(n) is int and n >= 0 for n in source_info.values()),
                     "需要有效的来源页数和板数")
        if source is not None:
            path = Path(source).absolute()
            _require(path.suffix.lower() == ".eprj3", "需要本机 .eprj3 工程")
            check_path(path)
            filename = path.name
            source_id = digest(os.path.normcase(str(path)))
            hasher = sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    hasher.update(chunk)
            fingerprint = hasher.hexdigest()
        data = dict(schema=_SCHEMA, id=_id(), name=name, source=filename, source_id=source_id,
                    source_sha256=fingerprint, source_info=source_info,
                    version=1, updated=_time(), entries=[], threads=[])
        folder = self._root() / data["id"]
        folder.mkdir(mode=0o700)
        with _lock(folder):
            _publish(folder, None, data)
        return self._view(data)

    @contextmanager
    def _edit(self, id, version):
        folder = self.directory(id)
        with _lock(folder):
            old = self._read(folder, version)
            data = deepcopy(old)
            data.update(version=old["version"] + 1, updated=_time())
            yield data
            _publish(folder, old, data)

    def note(self, id, kind, text, *, expected_version=None, replaces=None):
        _require(kind in ("requirement", "principle", "decision", "question"), "笔记类别无效")
        string(text, 2000)
        with self._edit(id, expected_version) as data:
            if replaces is not None:
                active = {row["id"] for row in data["entries"]} - {row["replaces"] for row in data["entries"]}
                _require(isinstance(replaces, str) and replaces in active, "待更正的记录不存在或已更正")
            data["entries"].append(dict(id=_id(), kind=kind, text=_message(text.strip()), at=data["updated"],
                                        thread=None, replaces=replaces))
        return self._view(data)

    def record(self, id, thread, state, action, error=None, *, expected_version=None):
        string(thread, 128)
        with self._edit(id, expected_version) as data:
            threads, now = data["threads"], data["updated"]
            key = digest(thread)
            if not threads or threads[-1]["key"] != key:
                _require(not any(t["key"] == key for t in threads), "此对话已经结束，请重新选择项目")
                threads.append(dict(key=key, at=now, events=[]))
            current = threads[-1]
            history = [["用户" if row["role"] == "user" else "助手", _message(row["text"])]
                       for row in state.get("history", []) if row.get("role") in ("user", "assistant")]
            previous = [pair for event in current["events"] for pair in event["messages"]]
            _require(history[:len(previous)] == previous, "对话历史不匹配，请刷新项目")
            messages = history[len(previous):]
            known = {row["text"] for row in data["entries"]}
            rows = [row for row in state.get("history", []) if row.get("role") in ("user", "assistant")]
            for (role, text), row in zip(messages, rows[len(previous):], strict=True):
                if role == "用户" and not (action == "board_guide" and error) and (
                        not row.get("live") or any(_PREFIX.match(s) for s in text.splitlines())):
                    for kind, quote in _classify(text):
                        if quote and quote not in known:
                            data["entries"].append(dict(id=_id(), kind=kind, text=quote, at=now,
                                                        thread=len(threads), replaces=None))
                            known.add(quote)
            questions = [_question(q) for q in state.get("questions", [])]
            findings = [] if error else _selection(state)
            if findings and any(event["decision"] == findings for event in current["events"]):
                findings = []
            checks = []
            for step in state.get("drawing_steps", []):
                kind = {"step": "绘制", "undo": "撤销"}.get(step["event"])
                _require(kind, "绘制事件无效")
                mode = {"stage": "分步审核", "continuous": "连续绘制"}[step["mode"]]
                checks.append(_text(f"{kind} {step['index']}/{step['total']} · {step['label']} · {mode}"))
            proof = "" if error else _verification(state, action)
            if proof:
                checks.append(proof)
            current["events"].append(dict(action=_ACTION.get(action, "项目活动"), at=now, messages=messages,
                                          decision=findings, verification=checks, questions=questions,
                                          error=_message(error) if error else ""))
        return self._view(data)
