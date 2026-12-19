"""Exercise the real file guard and approval flow with an in-process host substitute."""
from contextlib import chdir, contextmanager
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import folio_edit as edit
from copperpact.contract import digest
from copperpact.workspace import fingerprint
from tests.test_folio_guard import _fixture, _write


class Editor:
    def __init__(self):
        self.folder = Path("runs/drawing-result").resolve()
        self.path = self.folder/"Circuit"/"Circuit.eprj3"
        self.sid = "test"
        self.opens = 0
        self.events = []

    def check_host(self):
        return "test"

    @contextmanager
    def opened(self):
        self.opens += 1
        yield

    def guard(self):
        pass

    def call(self, command, *args):
        assert command == "invoke"
        assert args[args.index("--code")+1] == edit._TEXT
        data = json.loads(args[args.index("--args")+1])
        phase = data["phase"]
        self.events.append((phase, data["page"]))
        if phase == "write":
            # Only the expected new string is accepted on the one requested page.
            assert data["page"] == "two" and data["index"] == 1
            assert data["changes"][0]["after"] == "Verify load"
            page = self.path.parent/"two.esch2"
            raw = page.read_text(encoding="utf8")
            page.write_text(raw.replace("Check output bias","Verify load"),encoding="utf8")
        return dict(ids=[row["id"] for row in data["changes"]])


class FolioEditTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.base, self.user = Path("runs/drawing-original"), Path("runs/drawing-manual")
        files, records = _fixture()
        _write(self.base,files)
        files["one.esch2"] = files["one.esch2"].replace("Check input range","Hand adjustment")
        _write(self.user,files)
        self.before = fingerprint(self.user,pages=2)
        self.original = fingerprint(self.base,pages=2)
        records["job"]["library"] = {"C23":dict(pins=[["A","input"],["B","return"]])}
        records["observed"]["input_sha256"] = digest(records["job"])
        records["report"].update(project_sha256=self.original, input_sha256=digest(records["job"]),
                                 observed_sha256=digest(records["observed"]))
        self.netlist = dict(rows=[dict(ref="X7", uid="same", code="C23", footprint="padset",
                                pins=[["A","LINK","input"],["B","LINK","return"]])], drc=[])
        records["netlist"] = self.netlist
        for name, row in records.items():
            (self.base/(name+".json")).write_text(json.dumps(row),encoding="utf8")
        self.changes = [dict(page=2,id="note",before="Check output bias",after="Verify load")]
        self.host = Editor()
        self.factory = self.enterContext(patch.object(edit,"Project",return_value=self.host))
        self.invoke = self.enterContext(patch.object(edit,"_invoke",return_value=self.netlist))
        self.approval = edit.execute(self.base,self.user,self.changes)["input_sha256"]
        self.factory.assert_not_called()

    def apply(self):
        return edit.execute(self.base,self.user,self.changes,self.approval)

    def test_approved_copy_is_reopened_and_only_target_changes(self):
        other = deepcopy(self.netlist)
        other["rows"][0]["pins"].reverse()
        self.invoke.side_effect = [self.netlist,other]
        result = self.apply()
        self.assertEqual(result["mode"],"eda")
        self.assertTrue(result["consistent"])
        self.assertFalse(result["release_allowed"] or result["can_apply"])
        self.assertEqual(self.host.opens,2)
        self.assertEqual(self.host.events,[("check","two"),("write","two"),("read","two")])
        self.assertEqual(self.invoke.call_count,2)
        self.assertEqual(result["result_sha256"],fingerprint(self.host.folder,pages=2))
        self.assertEqual(fingerprint(self.base,pages=2),self.original)
        self.assertEqual(fingerprint(self.user,pages=2),self.before)

    def test_stale_or_conflicting_proposals_never_open_a_session(self):
        with self.assertRaisesRegex(ValueError,"摘要"):
            edit.execute(self.base,self.user,self.changes,approval="old")
        self.changes[0].update(page=1,before="Check input range")
        rejected = edit.execute(self.base,self.user,self.changes)
        self.assertEqual(rejected["status"],"rejected")
        self.approval = rejected["input_sha256"]
        self.assertFalse(self.apply()["can_apply"])
        self.factory.assert_not_called()

    def test_preflight_net_change_halts_before_edit(self):
        altered = deepcopy(self.netlist)
        altered["rows"][0]["pins"][0][1] = "OTHER"
        self.invoke.return_value = altered
        result = self.apply()
        self.assertEqual(result["status"],"rejected")
        self.assertEqual(result["checks"]["netlist"],["X7"])
        self.assertEqual(self.host.events,[("check","two")])
        self.assertEqual(fingerprint(self.host.folder,pages=2),self.before)

    def test_preflight_warning_alone_stops_before_writing(self):
        altered = deepcopy(self.netlist)
        altered["drc"].append(["warn", "ATTRMATCHCODE", ["X7"]])
        self.invoke.return_value = altered
        result = self.apply()
        self.assertEqual(result["phase"], "blocked")
        self.assertEqual(result["checks"]["netlist"], [])
        self.assertEqual(result["checks"]["drc"], altered["drc"])
        self.assertEqual(self.host.events, [("check", "two")])
        self.assertEqual(fingerprint(self.host.folder, pages=2), self.before)

    def test_reopen_drc_and_physical_identity_are_required(self):
        altered = deepcopy(self.netlist)
        altered["rows"][0]["uid"] = "wrong"
        altered["drc"].append(["warn","offline",[]])
        self.invoke.side_effect = [self.netlist,altered]
        result = self.apply()
        self.assertFalse(result["consistent"])
        self.assertEqual(result["checks"]["netlist"],["X7"])
        self.assertEqual(result["checks"]["drc"],altered["drc"])

    def test_no_success_report_when_export_is_missing(self):
        self.invoke.side_effect = [self.netlist,dict(rows=[])]
        with self.assertRaisesRegex(edit.EdaError,"未完成"):
            self.apply()
        self.assertFalse((self.host.folder/"report.json").exists())
        self.assertTrue((self.host.folder/"before.json").exists())
        self.assertEqual(fingerprint(self.user,pages=2),self.before)
