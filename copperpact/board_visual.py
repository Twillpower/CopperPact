"""Staged PCB edits in an owned, visible LCEDA session."""

from hashlib import sha256

from . import board_native as native
from .board_marks import strokes
from .contract import digest
from .drawing import store
from .library import EdaError, require
from .visual import Takeover
from .workspace import files_of, fingerprint, restore


def _steps(board):
    yield "导入原理图器件和网络", "import", []
    yield f"绘制板框、放置 {len(board['parts'])} 个器件并排布丝印", "place", []
    # Keep the approved order, even when the same net occurs in disjoint runs.
    for op, name in (("vias", "过孔"), ("lines", "走线")):
        rows = board[op]
        start = 0
        while start < len(rows):
            net = rows[start][0]
            end = start + 1
            while end < min(start + 16, len(rows)) and rows[end][0] == net:
                end += 1
            yield f"{name} · {net} · {start+1}–{end}/{len(rows)}", op, rows[start:end]
            start = end


def labels(board):
    return [label for label, _, _ in _steps(board)]


def _sha(data):
    return digest({name:sha256(raw).hexdigest() for name, raw in data.items()})


def _ids(items):
    result = {ref:c["id"] for ref, c in items.items()}
    require(all(type(uid) is str and uid for uid in result.values()), "原生器件身份不完整")
    return result


def _points(board, items, ink):
    points = native._placement(board, items, ink)
    if "designators" in (ink or {}):
        require([row[1:] for row in points] == ink["designators"], "位号排位与预览不符")
    return points


def _initial_labels(items, indexed, observed):
    """Bind every designator before allowing its position to be changed."""
    labels = {uid:attr for uid, attr in indexed["ATTR"].items() if attr["key"] == "Designator"}
    live = {attr["id"]:attr for attr in observed["labels"]}
    owners = {item["id"]:ref for ref, item in items.items()}
    require(len(live) == len(observed["labels"]) == len(owners) and live.keys() == labels.keys()
            and {row["parentId"] for row in labels.values()} == owners.keys(), "导入位号缺失或重复")
    for uid, row in labels.items():
        attr = live[uid]
        require(row["parentId"] == attr["parentId"] and row["key"] == attr["key"] and
                row["value"] == attr["value"] == owners[row["parentId"]] and
                row["locked"] is attr["locked"] is False and
                row["valueVisible"] is attr["valueVisible"] is True and
                all(native._um(row[k]) == native._um(attr[k]) for k in ("x", "y")),
                "导入位号被锁定或内容、位置、归属变化")


class Plan:
    """Recompute each cumulative target from the approved plan, never the journal."""

    def __init__(self, folder, key, source, snapshot, geometry, board, ink):
        self.folder, self.key, self.source = folder, key, source
        self.snapshot, self.geometry = snapshot, geometry
        self.board, self.ink = board, ink
        self.steps = list(_steps(board))
        self.labels = [label for label, _, _ in self.steps]
        self.marks = strokes(ink)

    def _verify(self, index, data, receipt, observed):
        raw = native._protected(self.snapshot, data)
        if index == 0:
            require(data == self.snapshot and receipt == {} and observed is None, "起始 PCB 断点不符")
            return
        if self.ink:
            native._embedded(self.snapshot, raw, self.source)
        imported = native._components(self.source, receipt["imported"])
        placed = receipt["placed"]
        items = native._components(self.source, observed, self.board if index >= 2 else None)
        require(_ids(imported) == _ids(items), "导入后器件身份发生变化")
        points = _points(self.board, imported, self.ink)
        if index == 1:
            # importChanges chooses temporary locations. Bind them to the saved
            # component origins, but verify pad geometry against the final plan.
            require(placed is None and observed["border"] == [] and not observed.get("marks")
                    and imported == items, "导入结果变化或出现提前绘制的板框")
            temporary = dict(self.board, parts=[
                dict(ref=ref, rotation=0, at=[native._um(c["x"]), native._um(c["y"])])
                for ref, c in items.items()])
            native._pads(raw, self.board, self.source, items, geometry=self.geometry)
            indexed, _ = native._indexed(raw, self.key["pcb"], temporary, self.source, items, observed)
            require(not indexed["POLY"], "导入时出现额外图元")
            _initial_labels(items, indexed, observed)
        else:
            mark_ids = placed.get("marks", [])
            require(placed["points"] == points and type(mark_ids) is list and
                    len(set(mark_ids)) == len(mark_ids) == len(self.marks) and
                    all(type(uid) is str and uid and uid != placed["outline"] for uid in mark_ids),
                    "放置位置或标识与预览不符")
            # Designators reserve space for *all* planned vias, including those
            # not yet created. Only the copper comparison uses partial lists.
            indexed, _ = native._placed(raw, self.key["pcb"], self.board, self.source,
                                        items, observed, placed["outline"], geometry=self.geometry,
                                        ink=self.ink, mark_ids=mark_ids)
        expected = {"lines":[], "vias":[]}
        for _, op, rows in self.steps[2:index]:
            expected[op].extend(rows)
        for op, rows in expected.items():
            ids = receipt[op]
            require(type(ids) is list and len(set(ids)) == len(ids) == len(rows)
                    and all(type(uid) is str and uid for uid in ids)
                    and (op != "vias" or set(ids) == set(indexed["VIA"])), "阶段铜回执不符")
        native._copper(indexed, observed, expected["lines"], expected["vias"])
        return digest(indexed["RULE"])

    def validate(self, resume):
        index, data, receipt = resume["index"], resume["data"], resume["receipt"]
        require(type(index) is int and type(resume["total"]) is int
                and 0 <= index <= resume["total"] == len(self.steps)
                and resume["actions"] == self.labels and _sha(data) == resume["sha256"],
                "PCB 断点步骤或文件摘要不符")
        rules = self._verify(index, data, receipt, receipt.get("observed"))
        require(receipt.get("rules") == rules, "PCB 断点规则不符")

    def _guard(self, project, data):
        require(fingerprint(self.folder) == self.source["source_sha256"], "原理图发生变化")
        require(files_of(project.folder) == data, "PCB 文件已变化，停止自动操作")

    def focus(self, project, index, saved):
        data, _, receipt = saved
        state = native._invoke(project, self.key, "focus", board=self.board["board"],
                               empty=index == 0, unplaced=index == 1,
                               withMarks=index >= 2 and bool(self.marks))
        self._guard(project, data)
        rules = self._verify(index, data, receipt, state["observed"])
        require(rules == receipt.get("rules"), "重开后 PCB 规则发生变化")
        return self._stamp(state)

    def _stamp(self, state):
        stamp = state["stamp"]
        require(type(stamp) is list and len(stamp) == 4 and stamp[0] == self.key["pcb"]
                and type(stamp[1]) is str and stamp[1]
                and all(type(n) is int for n in stamp[2:]), "PCB 画布身份不符")
        return stamp

    def _advance(self, project, index, receipt, live):
        _, op, rows = self.steps[index]
        args = dict(live=live, withMarks=index >= 1 and bool(self.marks))
        if op in ("import", "place"):
            args["board"] = self.board["board"]
        if op == "place":
            items = native._components(self.source, receipt["imported"])
            args["points"] = _points(self.board, items, self.ink)
            if "designators" in (self.ink or {}):
                args["designatorMil"] = self.ink["settings"]["designator_mil"]
            if self.marks:
                args["marks"] = self.marks
        elif rows:
            args["rows"] = rows
        state = native._invoke(project, self.key, op, **args)
        try:
            return self._accept(project, index, receipt, live, state, args)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            store(project.folder, f"native-stage-{index+1}-failed.json", state)
            raise

    def _accept(self, project, index, receipt, live, state, args):
        _, op, _ = self.steps[index]
        stamp = self._stamp(state)
        require(stamp[1] == live[1], "PCB 标签页发生变化")
        observed, created = state["observed"], state["created"]
        current = dict(receipt, observed=observed)
        if op == "import":
            require(created is None and type(observed["pins"]) is list and type(observed["items"]) is list,
                    "导入回执不完整")
            current.update(imported={k:observed[k] for k in ("pins", "items")},
                           placed=None, lines=[], vias=[])
        elif op == "place":
            current["placed"] = dict(created, points=args["points"])
        else:
            current[op] = receipt[op] + created["ids"]
        data = files_of(project.folder)
        rules = self._verify(index+1, data, current, observed)
        require(index == 0 or receipt["rules"] == rules, "绘制期间 PCB 规则发生变化")
        current["rules"] = rules
        self._guard(project, data)
        return (data, _sha(data), current), stamp

    def _session(self, project, controller, ask, start, history):
        total = len(self.steps)
        with project.opened(visible=True):
            live = self.focus(project, start + len(history)-1, history[-1])
            controller.attach(project.folder.name, live[1])
            while True:
                index = start + len(history)-1
                controller.board_journal.save(project.folder, self.labels, index, history[-1])
                label = self.labels[index] if index < total else "PCB 已保存，可撤销或重开验收"
                command = ask(index, total, label)
                if command == "take":
                    raise Takeover(f"PCB 已交给你编辑 · {project.folder.name}。自动操作已停止，当前版本未核验。")
                data, _, receipt = history[-1]
                self._guard(project, data)
                if command in ("undo", "finish"):
                    require((command == "undo" and index > start)
                            or (command == "finish" and index == total), "PCB 控制步骤无效")
                    checked = native._invoke(project, self.key, "check", live=live)
                    require(checked.get("checked") is True, "PCB 当前画布核对失败")
                    return command
                require(command in ("step", "run") and index < total, "无效 PCB 控制指令")
                saved, live = self._advance(project, index, receipt, live)
                history.append(saved)
                require(sum(len(v) for files, _, _ in history for v in files.values())
                        <= 128_000_000, "PCB 保存点超过内存上限，已保留现场")

    def perform(self, controller, project):
        resume = controller.board_journal.resume
        start = resume["index"] if resume else 0
        initial = ((resume["data"], resume["sha256"], resume["receipt"]) if resume
                   else (self.snapshot, _sha(self.snapshot), {}))
        history = [initial]
        with controller.panel(kind="pcb") as ask:
            if start:
                controller.resume_at(start, self.labels[start-1])
            while True:
                command = self._session(project, controller, ask, start, history)
                self._guard(project, history[-1][0])
                if command == "finish":
                    _evidence(project.folder, history[-1][2])
                    return project, history[-1]
                history.pop()
                project = restore(*history[-1][:2])
                self.target = project.folder
                require(project.check_host().split(".")[:3] == ["4", "1", "128"],
                        "撤销时 PCB 桥接版本变化")
                store(project.folder, "native-source.json", dict(source=self.source, board=self.board))
                if self.ink:
                    store(project.folder, "native-silk.json", self.ink)


def _evidence(folder, receipt):
    """Keep the native export verifier's original 100-row evidence format."""
    store(folder, "native-import.json", receipt["imported"])
    store(folder, "native-place.json", receipt["placed"])
    for op in ("vias", "lines"):
        ids = receipt[op]
        for i in range(0, len(ids), 100):
            store(folder, f"native-{op}-{i}.json", dict(ids=ids[i:i+100]))


def validate(folder, source_sha256, board, ink, resume):
    """Preview a resume without invoking LCEDA or allocating a project."""
    try:
        key, source, snapshot, geometry, revision = native._source(
            folder, source_sha256, board, pth=(ink or {}).get("pth", {}).get("settings"))
        if ink:
            snapshot, ink = native._derived(snapshot, board, source, ink["settings"], ink, revision=revision)
        Plan(folder, key, source, snapshot, geometry, board, ink).validate(resume)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise EdaError(f"PCB 断点格式或来源不符 · {exc}") from exc
