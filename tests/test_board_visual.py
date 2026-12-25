"""In-memory editor and hand-measured native records. No LCEDA process."""

from contextlib import chdir, contextmanager, nullcontext
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from copperpact import board_native as native, board_visual as visual
from copperpact.library import EdaError, Project
from copperpact.live_control import current
from copperpact.visual import Takeover
from copperpact.workspace import files_of, fingerprint
from tests.test_board_native import archive, record, sample
from tests.test_fast_invoke import Endpoint


class Editor:
    def __init__(self, *, drawing):
        assert drawing
        self.folder = Path(tempfile.mkdtemp(dir=Path.cwd().resolve()/"runs", prefix="drawing-"))
        self.path = self.folder/"Circuit"/"Circuit.eprj3"
        self.opens = []
        self.handoff = False

    def check_host(self):
        return "4.1.128.test"

    @contextmanager
    def opened(self, *, visible=False):
        self.opens.append(visible)
        try:
            yield
        except BaseException:
            self.handoff = visible
            raise


class StageTest(unittest.TestCase):
    def setUp(self):
        self.probe = self.enterContext(patch.object(native.Project, "probe_pcb"))
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(directory))
        self.folder = Path.cwd()/"runs"/"drawing-source"
        circuit = self.folder/"Circuit"
        circuit.mkdir(parents=True)
        (circuit/"Circuit.eprj3").write_text('{"profile":{"pcbs":{"pcb":{"version":2}}}}')
        (circuit/"A.esch2").write_bytes(b"source")
        blank = record("DOCHEAD", None, dict(docType="PCB", uuid="pcb"))
        (circuit/"B.epcb2").write_text(blank, encoding="utf8")
        self.sha = fingerprint(self.folder)
        self.blank = files_of(self.folder)
        self.key = dict(page="sheet", pcb="pcb")
        self.board, source, raw, self.read = sample("电源", "R5")
        source["source_sha256"] = self.sha
        self.fixture = (self.key, source, self.blank, None, None)
        self.raw = [self.blank["B.epcb2"]] + [
            raw.partition(('{"type": "'+kind+'"').encode())[0] for kind in ("POLY", "VIA", "LINE")
        ] + [raw]
        self.ops, self.projects = [], []
        self.enterContext(patch("copperpact.workspace.Project", Editor))
        self.enterContext(patch.object(native, "_source", return_value=self.fixture))
        self.enterContext(patch.object(native, "_invoke", side_effect=self.invoke))
        self.enterContext(patch.object(native, "_write", side_effect=AssertionError("background write")))
        self.snapshots = []
        self.controller = Mock()
        self.controller.panel.return_value = nullcontext(self.controller)
        self.journal = self.controller.board_journal
        self.journal.resume = None
        self.journal.save.side_effect = self.save
        self.addCleanup(current.reset, current.set(self.controller))

    def save(self, folder, labels, index, checkpoint):
        data, sha, receipt = checkpoint
        self.assertEqual(data, files_of(folder))
        self.assertEqual(sha, fingerprint(folder))
        self.snapshots.append(dict(data=data, sha256=sha, receipt=receipt, actions=labels,
                                   index=index, total=len(labels)))

    def invoke(self, project, key, op, **payload):
        self.assertEqual(key, self.key)
        self.ops.append(op)
        if not self.projects or project != self.projects[-1]:
            self.projects.append(project)
        path = project.folder/"Circuit"/"B.epcb2"
        index = self.raw.index(path.read_bytes())
        tab = "tab-" + str(len(project.opens))
        if op != "focus":
            self.assertEqual(payload["live"], ["pcb", tab, 200, index])
        if op == "check":
            return dict(checked=True)
        if op == "read":
            return self.read
        if op == "gerber":
            return archive()
        created = None
        if op == "focus":
            self.assertEqual(not index, payload["empty"])
        else:
            self.assertEqual(op, ["import", "place", "vias", "lines"][index])
            if op == "place":
                self.assertEqual(payload["points"], [["dev", "R5", 2540, 2540, 1360, 3500, 42, 7, 0]])
                created = dict(outline="edge")
            elif op in ("vias", "lines"):
                self.assertEqual(payload["rows"], self.board[op])
                # Two originals become three persisted segments in this fixture.
                created = dict(ids=["via"] if op == "vias" else ["s", "diagonal"])
            index += 1
            path.write_bytes(self.raw[index])
        observed = deepcopy(self.read)
        del observed["ratlines"], observed["drc"]
        if index < 4:
            observed["lines"] = []
        if index < 3:
            observed["vias"] = []
        if index < 2:
            observed["border"] = []
        return dict(created=created, observed=observed if index else None,
                    stamp=["pcb", tab, 200, index])

    def run_steps(self, *commands):
        self.controller.side_effect = commands
        return native.apply(self.folder, self.sha, self.board)

    def test_visible_undo_to_blank_and_before_finish(self):
        result = self.run_steps("step", "undo", "step", "run", "run", "step", "undo", "step", "finish")
        self.controller.panel.assert_called_once_with(kind="pcb")
        self.assertEqual([s["index"] for s in self.snapshots], [0,1,0,1,2,3,4,3,4])
        self.assertEqual([p.opens for p in self.projects], [[True], [True], [True, True]])
        self.assertEqual(len({p.folder for p in self.projects}), 3)
        self.assertEqual(self.snapshots[2]["data"], self.blank)
        self.assertEqual(self.ops[-4:], ["check","focus","read","gerber"])
        self.assertEqual(result["status"], "review_required")
        self.assertFalse(result["release_allowed"])
        self.assertEqual(fingerprint(self.folder), self.sha)
        self.assertEqual(files_of(self.projects[0].folder)["B.epcb2"], self.raw[1])
        self.assertEqual(files_of(self.projects[1].folder)["B.epcb2"], self.raw[4])
        target = self.projects[-1]
        self.assertTrue(target.handoff)
        self.assertEqual(Path(result["folder"]), target.folder)
        self.assertEqual(native._evidence(target.folder, "lines-0"), {"ids":["s","diagonal"]})
        self.assertTrue((target.folder/"Gerber.zip").exists())
        native.check_export(self.folder, self.sha, self.board, result)

    def test_take_preview_resume_in_new_copy_no_replay(self):
        with self.assertRaisesRegex(Takeover, "drawing-.*未核验") as takeover:
            self.run_steps("step", "step", "take")
        original = self.projects[-1]
        self.assertIn(original.folder.name, str(takeover.exception))
        self.assertTrue(original.handoff)
        checkpoint = self.snapshots[-1]
        before = list(self.ops)
        visual.validate(self.folder, self.sha, self.board, None, checkpoint)
        self.assertEqual(self.ops, before)
        self.journal.resume = checkpoint
        self.ops.clear()
        self.run_steps("step", "step", "finish")
        self.assertEqual(self.ops, ["focus", "vias", "lines", "check", "focus", "read", "gerber"])
        self.controller.resume_at.assert_called_once_with(2, checkpoint["actions"][1])
        self.assertEqual(files_of(original.folder), checkpoint["data"])
        self.assertNotEqual(self.projects[-1].folder, original.folder)

    def test_checkpoint_rechecks_native_geometry_and_protected_files(self):
        with self.assertRaises(Takeover):
            self.run_steps("step", "step", "step", "take")
        valid = self.snapshots[-1]
        for state in self.snapshots:
            visual.validate(self.folder, self.sha, self.board, None, state)
        for key, value in (("index", 2), ("total", True), ("actions", ["bad"]), ("sha256", "a"*64)):
            with self.subTest(key=key), self.assertRaises(EdaError):
                visual.validate(self.folder, self.sha, self.board, None, dict(valid, **{key:value}))
        for name, wrong in (("B.epcb2", self.raw[4]), ("B.epcb2", self.raw[2]), ("A.esch2", b"edited"),
                            ("B.epcb2", self.raw[3].replace(b'"holeDiameter": 15', b'"holeDiameter": 18')),
                            ("B.epcb2", self.raw[3].replace(b'"width": 10', b'"width": 11'))):
            data = dict(valid["data"], **{name:wrong})
            forged = dict(valid, data=data, sha256=visual._sha(data))
            with self.subTest(name=name), self.assertRaises(EdaError):
                visual.validate(self.folder, self.sha, self.board, None, forged)
        tampered = deepcopy(valid)
        tampered["receipt"]["vias"][0] = "other"
        self.journal.resume = tampered
        before = list(self.ops)
        with self.assertRaisesRegex(EdaError, "回执"):
            self.run_steps("step")
        self.assertEqual(self.ops, before)

    def test_unavailable_channel_stops_before_creating_a_copy(self):
        self.probe.side_effect = EdaError("no channel")
        with self.assertRaisesRegex(EdaError, "no channel"):
            native.apply(self.folder, self.sha, self.board)
        self.assertEqual(list(self.folder.parent.iterdir()), [self.folder])
        self.assertEqual(self.ops, [])

    def test_invalid_command_never_writes(self):
        for command in ("finish", "undo", "skip"):
            self.ops.clear()
            with self.subTest(command=command), self.assertRaises(EdaError):
                self.run_steps(command)
            self.assertEqual(self.ops, ["focus"])

    def test_manual_change_while_waiting_blocks_next_operation(self):
        def editor_change(*args):
            path = self.projects[-1].folder/"Circuit"/"B.epcb2"
            path.write_bytes(b"edited")
            return "run"
        self.controller.side_effect = editor_change
        with self.assertRaisesRegex(EdaError, "文件已变化"):
            native.apply(self.folder, self.sha, self.board)
        self.assertEqual(self.ops, ["focus"])
        self.assertTrue(self.projects[-1].handoff)

    def test_final_drc_still_required(self):
        self.read["drc"]["totalCount"] = 1
        with self.assertRaisesRegex(EdaError, "DRC"):
            self.run_steps("run","run","run","run","finish")
        self.assertEqual(self.ops[-1], "read")
        self.assertFalse((self.projects[-1].folder/"native-report.json").exists())

    def test_locked_imported_label_preserves_failure_before_checkpoint(self):
        self.read["labels"][0]["locked"] = True
        with self.assertRaisesRegex(EdaError, "位号被锁定"):
            self.run_steps("run", "run")
        self.assertEqual(self.ops, ["focus", "import"])
        self.assertEqual([row["index"] for row in self.snapshots], [0])
        failure = native._evidence(self.projects[0].folder, "stage-1-failed")
        self.assertTrue(failure["observed"]["labels"][0]["locked"])

    def test_reopen_must_match_saved_before_asking_for_more(self):
        with self.assertRaises(Takeover):
            self.run_steps("step", "step", "take")
        self.journal.resume = self.snapshots[-1]
        self.ops.clear()
        self.read["items"][0]["x"] += 1
        with self.assertRaisesRegex(EdaError, "器件位置不符"):
            self.run_steps("step")
        self.assertEqual(self.ops, ["focus"])

    def test_unknown_result_does_not_retry_or_checkpoint(self):
        def broken(*args, **kwargs):
            result = self.invoke(*args, **kwargs)
            if args[2] == "place":
                raise EdaError("连接丢失")
            return result
        with patch.object(native, "_invoke", side_effect=broken), self.assertRaisesRegex(EdaError, "连接丢失"):
            self.run_steps("run", "run", "run")
        self.assertEqual(self.ops, ["focus","import","place"])
        self.assertEqual(self.snapshots[-1]["index"], 1)
        self.assertEqual(files_of(self.projects[0].folder)["B.epcb2"], self.raw[2])
        self.assertTrue(self.projects[0].handoff)

    def test_batch_boundaries_follow_input(self):
        for net in ("RX", "信号"):
            lines = [[net,1,300,i,0,i+1,0] for i in range(21)]
            lines.insert(18, ["other",1,400,2,3,5,3])
            board = dict(parts=[], vias=[], lines=lines)
            steps = list(visual._steps(board))
            self.assertEqual([len(rows) for _, _, rows in steps[2:]], [16,2,1,3])
            self.assertEqual([row for _,_,rows in steps for row in rows], lines)
            self.assertIn(net, visual.labels(board)[2])


class TransportTest(unittest.TestCase):
    def test_session_is_guarded_and_reused_without_script_injection_or_replay(self):
        project = Project.__new__(Project)
        project.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        project.path = project.folder/"owned.eprj3"
        project.exe, project.visible, project.sid = "test-only.exe", True, "token"
        project.call = Mock(side_effect=AssertionError("command replay"))
        session = dict(origin="cli", headless=False, sessionId=project.sid, status="alive",
                       path=str(project.path))
        host = Endpoint(session)
        key, stamp = dict(pcb="pcb", page="sheet"), ["pcb","tab",20,3]
        net = "renamed ' }; throw Error('data')"
        with patch.object(subprocess, "Popen", return_value=host.child) as spawn:
            native._invoke(project, key, "focus", empty=True)
            self.addCleanup(project._stdio.close)
            native._invoke(project, key, "lines", rows=[[net,1,300,0,0,5,5]], live=stamp)
            params = host.calls[-1]["input"]
            self.assertEqual(params["args"]["rows"][0][0], net)
            self.assertNotIn(net, params["code"])
            self.assertEqual(params["code"], Path(native.__file__).with_suffix(".js").read_text("utf8"))
            host.session["status"] = "closed"
            with self.assertRaises(EdaError):
                native._invoke(project, key, "check", live=stamp)
            spawn.assert_called_once()
            self.assertEqual([c["path"] for c in host.calls], ["session.list","invoke"]*2 + ["session.list"])


@unittest.skipUnless(shutil.which("node"), "Node.js required for live bridge tests")
class BridgeTest(unittest.TestCase):
    def test_live_page_and_unsaved_changes_guard_before_mutation(self):
        script = r"""
const assert = require("node:assert/strict");
const src = require("node:fs").readFileSync("copperpact/board_native.js", "utf8");
const invoke = new (async function(){}).constructor("eda", "__CLI__", src);
let tabId="page", uuid="board", edits="", writes=[], zoom=[], opened=0, version=1, imported=false;
const yes = () => true, empty = () => [];
const item = {getState_X:()=>900, getState_Y:()=>300, getState_PrimitiveId:()=>"unit",
  getState_Layer:()=>1, getState_Rotation:()=>0, getState_PrimitiveLock:()=>false,
  getState_Designator:()=>"Q1", getState_UniqueId:()=>"component",
  getState_Footprint:()=>({uuid:"pkg"}),getState_Pads:empty};
const values = {PrimitiveId:"label",Key:"Designator",Value:"Q1",ParentPrimitiveId:"unit",
  PrimitiveLock:false,ValueVisible:true,KeyVisible:false,Layer:3,Rotation:0,Mirror:false,
  Reverse:false,FontSize:42,LineWidth:7,X:100,Y:300};
const label = Object.fromEntries(Object.keys(values).map(k=>["getState_"+k,()=>values[k]]));
const eda = {
  dmt_Project:{waitForReady:yes},
  dmt_Board:{getAllBoardsInfo:()=>[{pcb:{uuid:"board"},schematic:{page:[{uuid:"sheet"}]}}]},
  dmt_EditorControl:{openDocument:()=>{opened++; return tabId}, waitForDocumentReady:yes,
    activateDocument:yes, zoomToRegion:(...args)=>zoom.push(args)},
  sys_FileManager:{getDocumentSource:()=>'{"type":"DOCHEAD"}||{"docType":"FOOTPRINT","uuid":"pkg"}|\n'+
    '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"board","version":'+version+++'}|\n'+edits},
  dmt_SelectControl:{getCurrentDocumentInfo:()=>({tabId,uuid})},
  pcb_Document:{importChanges:()=>{writes.push("import");imported=true;return true},
    save:()=>{writes.push("save"); return true}},
  pcb_ManufactureData:{getNetlistFile:()=>({text:()=>'{"components":{}}'})},
  pcb_PrimitiveComponent:{getAll:()=>imported?[item]:[], get:()=>item,modify:()=>writes.push("move")},
  pcb_PrimitiveAttribute:{getAll:()=>imported?[label]:[],modify:()=>writes.push("label")},
  pcb_PrimitiveLine:{getAll:empty}, pcb_PrimitivePolyline:{getAll:empty,
    create:()=>{writes.push("edge");return {getState_PrimitiveId:()=>"outline"}}},
  pcb_MathPolygon:{createPolygon:yes},
  pcb_PrimitiveRegion:{getAll:empty}, pcb_PrimitiveVia:{getAll:empty,
    create:(...args)=>{writes.push(args);return {getState_PrimitiveId:()=>"v"}}}
};
const call = args=>invoke(eda,{args:{page:"sheet",pcb:"board",board:[0,0,25400,12700],...args}});
(async()=>{
  const focus = await call({op:"focus", empty:true});
  assert.deepEqual(zoom,[[-200,1200,700,-200,"page"]]);
  const live = focus.stamp;
  assert.deepEqual(live.slice(0,2),["board","page"]);
  const vias = {op:"vias", live, rows:[["N",2540,5080,762,381]]};
  tabId = "other";
  assert.ok((await call(vias)).failure);
  tabId = "page"; uuid = "wrong";
  assert.ok((await call(vias)).failure);
  uuid = "board"; edits = '{"type":"LINE"}||{"id":"new"}|\n';
  assert.ok((await call(vias)).failure);
  assert.ok((await call({op:"check", live})).failure);
  assert.deepEqual(writes,[]);
  edits = "";
  assert.deepEqual(await call({op:"check",live}), {checked:true});
  const start=await call({op:"import", live});
  assert.deepEqual(start.observed.items[0].id, "unit");
  assert.deepEqual(zoom[1],[700,1100,500,100,"page"]);
  const placed=await call({op:"place", live:start.stamp, points:[["unit","Q1",2540,5080,2540,7620,42,7,0]]});
  assert.deepEqual(placed.created, {outline:"outline"});
  assert.deepEqual(zoom[2],zoom[0]);
  const result=await call(vias);
  assert.deepEqual(result.created,{ids:["v"]});
  assert.deepEqual(writes,["import","save","edge","move","label","save",["N",100,200,15,30],"save"]);
  eda.pcb_PrimitiveVia.create=()=>{
    tabId = "changed";
    writes.push("first via");
    return {getState_PrimitiveId:()=>"v2"};
  };
  const stopped=await call({...vias, rows:[...vias.rows,...vias.rows]});
  assert.ok(stopped.failure);
  assert.deepEqual(writes.slice(8), ["first via"]);
  assert.equal(opened,1);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        result = subprocess.run(["node", "-"], input=script, encoding="utf8", timeout=15,
                                cwd=Path(__file__).resolve().parents[1], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
