from contextlib import chdir, redirect_stdout, redirect_stderr, nullcontext
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from copperpact.cli import main
from copperpact.drawing import reopen, store
from copperpact.library import EdaError
from copperpact.revision import merge, revise, translate
from copperpact.sheet import prepare, verify
from copperpact.workspace import fingerprint
from tests.test_sheet import fixture, readback
from tests.test_recovery import PNG, PNG_BASE64


def request(**changes):
    return dict(dict(schema="copperpact.moves.v1", project_id="alpha", attempt=1,
                     allow=["first"], locked=[], moves={"first":[110,660]}), **changes)


class RevisionTests(unittest.TestCase):
    def test_reversed_line_order_only(self):
        base = readback()
        edited = readback()
        edited["parts"][0].update(at=[110,660], points=[[110,650],[110,670]])
        edited["wires"][0]["line"] = [130,650,110,650]
        edited["wires"][1]["line"] = [110,670,130,670]
        edited["wires"].reverse()
        job = prepare(*fixture())
        self.assertEqual(merge(job, base, edited, request())[2], [])
        for change in ({"net":""}, {"id":"new"}, {"line":[130,650,115,650]},
                       {"line":[135,650,110,650]}):
            broken = deepcopy(edited)
            broken["wires"][-1].update(change)
            with self.assertRaises(ValueError):
                merge(job, base, broken, request())

    def test_renamed_vertical_mixed_direction(self):
        base = readback()
        base["parts"][0].update(ref="P73", points=[[110,650],[120,650]])
        base["wires"][0]["line"] = [110,630,110,650]
        base["wires"][1]["line"] = [120,650,120,630]
        after, moves = translate(base, {"P73":[115,665]})
        self.assertEqual(after["parts"][0]["points"], [[110,655],[120,655]])
        self.assertEqual([(w["line"],w["net"]) for w in moves[0]["wires"]],
                         [([110,630,110,655],"A"), ([120,655,120,630],"B")])
        self.assertEqual(after["wires"][2:], base["wires"][2:])
        self.assertEqual(base["wires"][1]["line"], [120,650,120,630])

    def test_reject_unsupported_leads(self):
        for line in ([115,650,240,670], [115,650,125,650,125,650,125,635]):
            obs = readback()
            obs["wires"][0]["line"] = line
            with self.assertRaises(ValueError):
                translate(obs, {"J7":[110,660]})
        obs = readback()
        obs["parts"][1]["points"][1] = [240,650]
        obs["parts"][1]["points"][0] = [240,670]
        obs["wires"][2]["line"] = [240,670,255,670]
        obs["wires"].pop()
        obs["wires"][0]["line"] = [115,650,240,650]
        with self.assertRaisesRegex(ValueError, "共享"):
            translate(obs, {"J7":[110,660]})

    def test_unrelated_edit_preserved(self):
        base = readback()
        user, _ = translate(base, {"J9":[235,660]})
        job, final, moves, manual = merge(prepare(*fixture()), base, user, request())
        self.assertEqual(manual, {"J9":[235,660]})
        self.assertEqual(final["parts"][1], user["parts"][1])
        self.assertEqual(final["wires"][2:], user["wires"][2:])
        self.assertEqual(job["parts"]["first"]["at"], [110,660])
        self.assertEqual(len(moves), 1)
        self.assertEqual(len(moves[0]["wires"]), 2)
        self.assertEqual(base, readback())

    def test_same_change_and_conflict(self):
        base, job = readback(), prepare(*fixture())
        user, _ = translate(base, {"J7":[110,660]})
        self.assertFalse(merge(job, base, user, request())[2])
        with self.assertRaisesRegex(ValueError, "冲突"):
            merge(job, base, user, request(moves={"first":[105,660]}))

    def test_protection(self):
        base, job = readback(), prepare(*fixture())
        user, _ = translate(base, {"J9":[235,660]})
        for change in (request(locked=["other"]), request(locked=["first"]),
                       request(attempt=4), request(allow=[]), request(project_id="else"),
                       request(moves={"first":[115,661]}), request(moves={"first":[235,660]})):
            with self.assertRaises(ValueError):
                merge(job, base, user, change)
        for attr in ("uid", "primitive", "ref", "pins", "local_footprint"):
            changed = deepcopy(user)
            changed["parts"][0][attr] = None
            with self.assertRaises(ValueError):
                merge(job, base, changed, request())

    def test_stale_token(self):
        base, job = readback(), prepare(*fixture())
        snap = job, base, {}, "original"
        with patch("copperpact.revision.snapshot", return_value=snap):
            token = revise("old", "active", request())["approval"]
        for user in (base, translate(base, {"J9":[235,660]})[0]):
            with patch("copperpact.revision.snapshot", side_effect=[snap, (job,user,{},"modified")]), \
                    patch("copperpact.revision.clone") as clone:
                with self.assertRaisesRegex(ValueError, "失效"):
                    revise("old", "active", request(), token)
                clone.assert_not_called()

    def test_cli_preview_and_modified_project(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        root = Path("runs/drawing-mock")
        circuit = root / "Circuit"
        circuit.mkdir(parents=True)
        (circuit / "Circuit.eprj3").write_text("{}")
        sheet = circuit / "P1.esch2"
        sheet.write_text("mock")
        job = prepare(*fixture())
        obs = dict(readback(), page="sheet")
        receipt = dict(page="sheet", ids={p["ref"]:p["primitive"] for p in obs["parts"]})
        report = dict(verify(job, obs), project_sha256=fingerprint(root))
        (root / "sheet.png").write_bytes(PNG)
        for name, data in [("drawing",job), ("observed",obs), ("receipt",receipt), ("report",report)]:
            store(root, name+".json", data)
        store(Path.cwd(), "move.json", request())
        args = ["revise",str(root),str(root),"move.json","--json"]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("subprocess.run") as host:
            self.assertEqual(main(args), 5)
            plan = json.loads(out.getvalue())
            self.assertEqual(plan["moves"][0]["wires"][0]["line"], [110,650,130,650])
            sheet.write_text("manual edit")
            self.assertEqual(main(args+["--approve",plan["approval"]]), 2)
            self.assertIn("工程已修改", err.getvalue())
            host.assert_not_called()
        self.assertEqual(sheet.read_text(), "manual edit")

    def test_reopened_wrong_or_missing_lead_cannot_become_baseline(self):
        job, expected, _, _ = merge(prepare(*fixture()), readback(), readback(), request())
        receipt = dict(page="sheet", ids={p["ref"]:p["primitive"] for p in expected["parts"]})
        for fault in (dict(net=""), dict(line=[115,650,130,650]), dict(line=[110,650,140,650])):
            root = Path(self.enterContext(tempfile.TemporaryDirectory()))
            project = Mock(folder=root)
            project.opened.return_value = nullcontext()
            obs = deepcopy(expected)
            obs.update(page="sheet", preview=PNG_BASE64)
            obs["wires"][0].update(fault)
            with self.subTest(fault=fault), patch("copperpact.drawing.invoke", return_value=obs):
                with self.assertRaises((ValueError, EdaError)):
                    reopen(project, job, receipt, "mock", expected=dict(expected,page="sheet"))
                self.assertTrue((root/"observed.json").is_file())
                self.assertFalse((root/"report.json").exists())
