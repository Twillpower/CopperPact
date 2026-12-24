"""Project notebooks are local, data-only and independent of the host editor."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from copperpact import project_store
from copperpact.contract import digest
from copperpact.project_store import ProjectStore


def page(project, prefix):
    return next(p["content"] for p in project["documents"] if p["path"].startswith(prefix))


class ProjectStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.store = ProjectStore(self.tmp / "projects")
        self.project = self.store.create("通信节点")
        self.id = self.project["id"]
        self.folder = self.store.directory(self.id)

    def test_independent_restart_and_read_only_source(self):
        source = self.tmp / "原件.eprj3"
        source.write_bytes(b"unrelated opaque data")
        info = dict(pages=4, pcbs=2)
        other = self.store.create("通信节点", source=source, source_info=info)
        self.assertNotEqual(self.id, other["id"])
        self.assertEqual(other["source"], source.name)
        self.assertEqual(other["source_sha256"], sha256(source.read_bytes()).hexdigest())
        self.assertEqual(source.read_bytes(), b"unrelated opaque data")
        self.assertIn("原理图 4 页 · PCB 2 块", page(other, "README"))
        source.unlink()
        changed = self.store.note(self.id, "principle", "信号成对走线")
        reopened = ProjectStore(self.store.root)
        self.assertEqual(reopened.load(other["id"]), other)
        self.assertEqual(reopened.load(self.id), changed)
        self.assertEqual({p["id"] for p in reopened.list()}, {self.id, other["id"]})
        for p in reopened.list():
            self.assertNotIn("knowledge", p)
            self.assertNotIn("documents", p)
        self.assertNotIn("信号成对走线", str(other))
        self.assertEqual(Path(changed["folder"]), self.folder)
        for doc in changed["documents"]:
            self.assertEqual((self.folder / doc["path"]).read_text(encoding="utf8"), doc["content"])
            if doc["path"] != "README.md":
                self.assertIn(doc["path"], page(changed, "README"))

    def test_questions_context_and_authorship(self):
        request = "主控外接传感器\n约束：板宽不大于四厘米\n设计原则：优先可测性\n选型依据：地线隔离"
        state = dict(history=[dict(role="context", text="上次对话"),
                              dict(role="user", text=request, provider={"cli": "无关字段"}),
                              dict(role="assistant", text="助手建议使用串行接口"),
                              dict(role="tool", text="执行工具")],
                     questions=[dict(text="需要哪个接口？", options=["开漏总线", "同步串行"])])
        first = self.store.record(self.id, "a", state, "send")
        self.assertIn("板宽", page(first, "docs/01"))
        self.assertIn("地线隔离", page(first, "docs/02"))
        self.assertIn("可测性", page(first, "docs/03"))
        self.assertIn("开漏总线", page(first, "docs/04"))
        self.assertIn("同步串行", page(first, "docs/04"))
        self.assertEqual([item["kind"] for item in first["knowledge"]],
                         ["requirement", "requirement", "principle", "decision"])
        self.assertNotIn("助手建议", str(first["knowledge"]))
        self.assertIn("助手建议", page(first, "conversations/0001"))
        for hidden in ("上次对话", "执行工具", "无关字段"):
            self.assertNotIn(hidden, str(first))
        state["history"].append(dict(role="user", text="采用同步串行接口"))
        state["questions"].clear()
        second = self.store.record(self.id, "a", state, "send")
        self.assertEqual(len(second["knowledge"]), 5)
        self.assertNotIn("开漏总线", page(second, "docs/04"))
        self.assertIn("开漏总线", page(second, "conversations/0001"))
        self.assertEqual(page(second, "conversations/0001").count("主控外接传感器"), 1)
        with self.assertRaises(ValueError):
            self.store.record(self.id, "a", dict(history=[]), "send")
        last = self.store.record(self.id, "b", dict(history=[]), "send")
        self.assertIn("conversations/0002.md", page(last, "README"))
        with self.assertRaises(ValueError):
            self.store.record(self.id, "a", state, "send")

    def test_explicit_correction_cannot_be_replayed(self):
        state = dict(history=[dict(role="user", text="外部上拉")])
        old = self.store.record(self.id, "x", state, "send")
        key = old["knowledge"][0]["id"]
        updated = self.store.note(self.id, "decision", "内部上拉", replaces=key, expected_version=old["version"])
        self.assertIn("已更正", page(updated, "docs/01"))
        self.assertIn("内部上拉", page(updated, "docs/02"))
        self.store.note(self.id, "question", "阻值待核")
        last = self.store.record(self.id, "y", state, "send")
        self.assertIn("阻值待核", page(last, "docs/04"))
        self.assertEqual([k["text"] for k in last["knowledge"]], ["内部上拉"])
        with self.assertRaises(ValueError):
            self.store.note(self.id, "principle", "重复替换", replaces=key)
        with self.assertRaises(ValueError):
            self.store.note(self.store.create("另一个项目")["id"], "decision", "外部上拉",
                            replaces=updated["knowledge"][0]["id"])

    def test_only_checked_evidence_and_steps_are_logged(self):
        state = dict(stage="preview", selected={"接口": "候选甲"},
                     preview=dict(source="逐脚清单", parts=[
                         dict(ref="A1", name="器件甲", code="ABC", pins=["信号", None]),
                         dict(ref="A2", name="器件乙", code="XYZ", pins={"P3": "信号"})]),
                     study=dict(manual=dict(mpn="型号", edition="第六版"), basis={"接口": "按照手册分配"},
                                allocations_ma={"接口": 8}, assumptions="仅作估算"))
        self.store.record(self.id, "x", state, "lookup")
        state["drawing_steps"] = [dict(event=kind, index=1, total=4, label="端口", mode="stage")
                                  for kind in ("step", "undo")]
        state["output"] = dict(verified=True, folder="独立副本", sha256="a"*64)
        blocked = self.store.record(self.id, "x", state, "create", error="接管绘制")
        self.assertIn("绘制 1/4", page(blocked, "docs/05"))
        self.assertIn("撤销 1/4", page(blocked, "docs/05"))
        self.assertIn("分步审核", page(blocked, "docs/05"))
        self.assertNotIn("重开核验通过", page(blocked, "docs/05"))
        self.assertIn("接管绘制", page(blocked, "docs/04"))
        state.update(stage="verified", drawing_steps=[])
        passed = self.store.record(self.id, "x", state, "create")
        evidence = page(passed, "docs/02")
        for term in ("候选甲", "2 → NC", "P3 → 信号", "第六版", "逐脚清单", "8 mA", "仅作估算"):
            self.assertEqual(evidence.count(term), 1)
        self.assertIn("重开核验通过", page(passed, "docs/05"))
        self.assertIn("独立副本", page(passed, "docs/05"))
        self.assertNotIn("接管绘制", page(passed, "docs/04"))
        self.assertEqual(passed["knowledge"], [])

    def test_offline_export_cannot_imply_native_verification(self):
        state = dict(board=dict(mode="offline", native=False, package="review.zip"))
        offline = self.store.record(self.id, "review", state, "export")
        self.assertIn("离线评审包", page(offline, "docs/05"))
        self.assertNotIn("原生板评审包", page(offline, "docs/05"))
        state["board"].update(mode="eda", native=True, pcb={"private": "excluded"})
        native = self.store.record(self.id, "review", state, "export")
        self.assertIn("原生板评审包", page(native, "docs/05"))
        self.assertNotIn("excluded", str(native))
        self.assertEqual(native["knowledge"], [])

    def test_no_history_grants_or_renderer_injection(self):
        state = dict(approval="e"*64, revision="old-revision", model_calls=17, eda=True,
                     board=dict(approval="board-approval", native=True),
                     history=[dict(role="user", text="配对码 secret-key"), dict(role="user", text="f"*64),
                              dict(role="user", text="请继续 " + "a"*96),
                              dict(role="user", text="这是" + "X"*32 + "。"),
                              dict(role="assistant", text="授权摘要 " + "d"*64)])
        self.store.record(self.id, "private-thread", state, "lookup", error="token=secret-error")
        result = self.store.note(self.id, "question", "![请求](https://invalid) <img>")
        for text in ("old-revision", "e"*64, "f"*64, "d"*64, "a"*96, "X"*32, "board-approval", "private-thread",
                     "secret-key", "secret-error", "model_calls"):
            for path in self.folder.rglob("*"):
                if path.is_file():
                    self.assertNotIn(text, path.read_text(encoding="utf8"))
        self.assertNotIn("![", page(result, "docs/04"))
        self.assertNotIn("<img>", page(result, "docs/04"))
        self.assertEqual(self.store.load(self.id)["knowledge"], [])

    def test_bad_names_paths_and_types(self):
        for bad in ("", "..", "../other", "name\\escape", "bad:stream", "\n", 32):
            with self.assertRaises(ValueError):
                self.store.create(bad)
            with self.assertRaises(ValueError):
                self.store.directory(bad)
        for kind, value in (("invalid", "x"), ("question", ""), ("decision", "x"*2001)):
            with self.assertRaises(ValueError):
                self.store.note(self.id, kind, value)
        with self.assertRaises(ValueError):
            self.store.create("test", source=self.folder / "project.json")
        with self.assertRaises(ValueError):
            self.store.create("test", source_info=dict(pages=2, pcbs=1))
        with self.assertRaises(ValueError):
            self.store.create("test", source="x.eprj3", source_info=dict(pages=True, pcbs=1))

    def test_corrupt_manifest_isolated_and_not_overwritten(self):
        other = self.store.create("正常项目")
        path = self.folder / "project.json"
        bad = json.loads(path.read_text(encoding="utf8"))
        bad["name"] = "unverified"
        tampered = dict(bad, entries=[{"approval": True}])
        tampered.pop("checksum")
        tampered["checksum"] = digest(tampered)
        for invalid in (json.dumps(bad), json.dumps(tampered), "{", "[]",
                        (Path(other["folder"]) / "project.json").read_text("utf8")):
            path.write_text(invalid, encoding="utf8")
            self.assertEqual([p["id"] for p in self.store.list()], [other["id"]])
            with self.assertRaises(ValueError):
                self.store.load(self.id)
            with self.assertRaises(ValueError):
                self.store.note(self.id, "question", "待定")
            self.assertEqual(path.read_text(encoding="utf8"), invalid)

    def test_edit_preflight_and_write_conflicts(self):
        self.store.check(self.id, 1)
        extra = self.folder / "drawings" / "sample"
        extra.mkdir(parents=True)
        (extra / "metadata").write_text("private", encoding="utf8")
        self.store.note(self.id, "question", "待定", expected_version=1)
        with self.assertRaises(ValueError):
            self.store.check(self.id, 1)
        with self.assertRaises(ValueError):
            self.store.note(self.id, "decision", "过期", expected_version=1)
        lock = self.folder / ".writing"
        lock.touch()
        with self.assertRaises(ValueError):
            self.store.note(self.id, "decision", "并发")
        lock.unlink()
        path = self.folder / "docs/03-principles.md"
        path.write_text("保留手改", encoding="utf8")
        with self.assertRaises(ValueError):
            self.store.check(self.id, 2)
        with self.assertRaises(ValueError):
            self.store.note(self.id, "principle", "覆盖")
        self.assertEqual(path.read_text(encoding="utf8"), "保留手改")
        self.assertEqual(self.store.load(self.id)["version"], 2)

    def test_multiple_links_or_reparse_attributes_rejected(self):
        path = self.folder / "README.md"
        real = Path.lstat

        def simulate(candidate):
            info = real(candidate)
            if candidate == path:
                return SimpleNamespace(st_mode=info.st_mode, st_size=info.st_size,
                                       st_file_attributes=attributes, st_nlink=count)
            return info

        with patch.object(Path, "lstat", simulate):
            for count, attributes in ((2, 0), (1, project_store.stat.FILE_ATTRIBUTE_REPARSE_POINT)):
                with self.assertRaises(ValueError):
                    self.store.check(self.id, 1)
                with self.assertRaises(ValueError):
                    self.store.note(self.id, "question", "拒绝链接")

    def test_interrupted_manifest_write_restores_all_pages(self):
        real = project_store._replace

        def fail(path, raw):
            if path.name == "project.json":
                raise OSError("synthetic failure")
            real(path, raw)

        with patch.object(project_store, "_replace", fail), self.assertRaises(OSError):
            self.store.record(self.id, "thread", dict(history=[dict(role="user", text="新需求")]), "send")
        self.assertEqual(self.store.load(self.id), self.project)
        self.assertFalse((self.folder / "conversations/0001.md").exists())
        self.store.check(self.id, 1)
