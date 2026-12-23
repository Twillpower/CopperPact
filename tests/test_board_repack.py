"""An archive failure must not replay a model request, an import or a Gerber export."""
from contextlib import chdir, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import agent_server, board_flow as flow, board_native as native
from copperpact.assistant import Conversation
from copperpact.contract import digest
from tests.test_board_chain import profile, save, sheet


class Repack(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network")))
        self.enterContext(patch.object(native, "apply", side_effect=AssertionError("write")))
        self.source = save(Path("runs/drawing-archive"), *sheet()).resolve()
        self.target = self.source.parent / "drawing-export"
        self.target.mkdir()
        self.op = self.source.parent / ("board-" + "7a"*16)
        self.op.mkdir()
        self.board = dict(lines=[["p", 2, 170, 500, 300, 2400, 300]], vias=[["p", 500, 300, 630, 300]],
                          pads=[{}, {}])
        obs = dict(lines=[["k1"], ["k2"]], vias=[["z"]], ratlines=0, drc=dict(totalCount=0))
        self.verified = dict(ids={"Q6":"dev"}, legacy_labels=False, project_sha256="b"*64,
                             readback_sha256=digest(obs), rules="c"*64)
        self.receipt = dict(mode="eda", status="review_required", release_allowed=False,
                            folder=self.target.as_posix(), project_sha256="b"*64, source_sha256="a"*64,
                            board_sha256=digest(self.board), gerber_sha256=sha256(b"layer").hexdigest(),
                            bridge="4.1.128.test", rules_sha256="c"*64, readback_sha256=digest(obs),
                            components=1, pads=2, lines=2, vias=1, ratlines=0, drc_errors=0)
        self.records = {"report":self.receipt, "export":{"data":"AA=="}, "readback":obs,
                        "lines-0":{"ids":["k"]}, "vias-0":{"ids":["z"]}}
        for name, row in self.records.items():
            self.put(name, row)

    def put(self, name, data):
        (self.target / ("native-"+name+".json")).write_text(json.dumps(data), encoding="utf8")

    def check(self):
        native.check_export(self.source, "a"*64, self.board, self.receipt)

    def test_require_complete_matching_export(self):
        self.enterContext(patch.object(native, "recovery", return_value=self.verified))
        exported = self.enterContext(patch.object(native, "_gerber", return_value=b"layer"))
        self.check()
        for name, row in (("report",dict(self.receipt,release_allowed=0)), ("vias-0",dict(ids=["y"])),
                          ("lines-0",dict(ids=[])), ("readback",dict(self.records["readback"],ratlines=1))):
            self.put(name, row)
            with self.subTest(name=name), self.assertRaises(OSError):
                self.check()
            self.put(name, self.records[name])
        exported.return_value = b"changed"
        with self.assertRaisesRegex(OSError, "不一致"):
            self.check()
        (self.target / "native-export.json").unlink()
        with self.assertRaisesRegex(OSError, "导出|证据"):
            self.check()

    def test_operation_scope_and_output_isolation(self):
        def repack(op, config=None):
            return flow.repack(self.source, config or profile(), op)
        scope = flow._prepare(self.source, profile(), True)[4]
        (self.op/"approved.json").write_text(json.dumps(scope), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "记录"):
            repack(self.op)
        (self.op/"native-receipt.json").write_text(json.dumps(self.receipt), encoding="utf8")
        original = {p.name:p.read_bytes() for p in self.op.iterdir()}
        with self.assertRaisesRegex(ValueError, "目录"):
            repack(self.target)
        other = profile()
        other["rules"]["limit"] += 1
        with self.assertRaisesRegex(ValueError, "原图"):
            repack(self.op, other)
        with patch.object(native, "check_export") as check, patch.object(flow, "_publish") as publish, \
                patch.object(flow, "audit_package") as audit:
            publish.return_value = dict(package="rechecked.zip", sha256="d"*64)
            result = repack(self.op)
            check.assert_called_once()
            self.assertNotEqual(publish.call_args.args[0], self.op)
            self.assertTrue(publish.call_args.args[6]["repacked"])
            audit.assert_called_once_with(result["package"], result["sha256"])
        self.assertEqual(original, {p.name:p.read_bytes() for p in self.op.iterdir()})
        (self.op / "review.zip").touch()
        with self.assertRaisesRegex(ValueError, "已有"):
            repack(self.op)

    def test_recovery_requires_complete_scope_and_no_original_receipt(self):
        for kw in (dict(recover=self.target), dict(exported=self.source),
                   dict(recover=self.target, exported=self.source, gerber_sha256="x"*64)):
            with self.assertRaisesRegex(ValueError, "同时指定"):
                flow.repack(self.source, profile(), self.op, **kw)
        args = dict(recover=self.target, exported=self.source, gerber_sha256="3"*64)
        prior = flow._prepare(self.source, profile(), True)[4]
        (self.op/"approved.json").write_text(json.dumps(prior), encoding="utf8")
        with patch.object(native,"recovery",return_value=self.verified):
            with self.assertRaisesRegex(ValueError, "范围"):
                flow.repack(self.source, profile(), self.op, **args)
            scope = flow._prepare(self.source, profile(), True, self.target)[4]
            self.assertEqual(scope["recover"], self.verified)
            (self.op/"approved.json").write_text(json.dumps(scope), encoding="utf8")
            (self.op/"native-receipt.json").write_text("{}", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "已有导出"):
                flow.repack(self.source, profile(), self.op, **args)

    def test_offline_recheck_two_reads_and_separate_gerber_digest(self):
        clone = self.source.parent/"drawing-duplicate"
        clone.mkdir()
        checked = dict(self.verified, folder=self.target.name)
        ink = {"changes":[]}
        body = {"board":self.board}
        self.put("source", body)
        self.enterContext(patch.object(native, "fingerprint", return_value=checked["project_sha256"]))
        self.enterContext(patch.object(native, "check_ink", return_value={"segments":2}))
        self.enterContext(patch.object(native, "_gerber", return_value=b"layer"))
        obs = dict(self.records["readback"], drc=dict(state="passed", totalCount=0, failedItems=0,
                   violations=[], groups=[dict(name=g,count=0) for g in native._GROUPS], checkedAt=123))
        self.put("readback",obs)
        checked["readback_sha256"]=digest(obs)
        later = dict(obs, drc=dict(obs["drc"], checkedAt=456))
        for name,data in (("source",body),("silk",ink),("readback",later),("export",{"data":"AA=="})):
            (clone/f"native-{name}.json").write_text(json.dumps(data), encoding="utf8")
        (clone/"Gerber.zip").write_bytes(b"layer")

        def check(sha=sha256(b"layer").hexdigest()):
            return native.recheck_recovery(self.source,"a"*64,self.board,checked,clone,sha,ink)

        result = check()
        self.assertTrue(result["offline_rechecked"])
        self.assertIsNone(result["bridge"])
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["readback_sha256"],digest(later))
        self.assertEqual(result["initial_readback_sha256"],digest(obs))
        self.assertFalse((clone/"native-report.json").exists())
        with self.assertRaisesRegex(OSError, "独立摘要"):
            check("a"*64)
        for name,bad in (("native-readback.json", dict(later,lines=[])),
                         ("native-readback.json", dict(later,ratlines=1)),
                         ("native-source.json", {}), ("native-silk.json", {}),
                         ("Gerber.zip", {"wrong":1})):
            file = clone/name
            data = file.read_bytes()
            file.write_text(json.dumps(bad),encoding="utf8")
            with self.subTest(file=name), self.assertRaises(OSError):
                check()
            file.write_bytes(data)
        (clone/"native-report.json").write_bytes(b"{}")
        with self.assertRaisesRegex(OSError,"只读恢复"):
            check()

    def test_archive_startup_cannot_enable_host_or_model(self):
        for options in (["--eda"], ["--codex-calls","1"], ["--datasheets"], ["--manual-copy","x"]):
            args = ["app", "--resume", "runs/drawing-source", "--archive-board", "op", "profile", *options]
            with patch("sys.argv",args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                agent_server.main()
            self.assertEqual(exc.exception.code, 2)
        for chat in (Conversation(allow_eda=True), Conversation(model_calls=1), Conversation(online=True)):
            with self.assertRaisesRegex(ValueError, "离线"):
                chat.resume_archive(self.source, self.op, profile())

    def test_restored_review_cannot_write_or_accept_stale_source(self):
        chat = Conversation()
        result = dict(repacked=True, source=dict(project_sha256="a"*64, drawing_sha256="b"*64),
                      package="bundle.zip", sha256="c"*64)
        def restore(folder):
            chat.stage = "verified"
            chat.saved = dict(sha256="a"*64, job_sha256="b"*64)
        with patch.object(chat,"_restore",side_effect=restore), patch.object(flow,"repack",return_value=result):
            chat.resume_archive(self.source, self.op, profile())
            self.assertEqual(chat.board_archive, ("bundle.zip", "c"*64))
            with self.assertRaisesRegex(ValueError, "仅供"):
                chat.advance(dict(action="export", approval="old", revision=chat.revision))
            chat.advance(dict(action="reset", revision=chat.revision))
            self.assertIsNone(chat.board_archive)
            result["source"]["project_sha256"] = "d"*64
            with self.assertRaisesRegex(ValueError, "来源"):
                chat.resume_archive(self.source, self.op, profile())
            self.assertIsNone(chat.board_archive)
