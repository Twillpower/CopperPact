"""Readback controls from hand-calculated mil geometry; no host or library database."""

from base64 import b64encode
from contextlib import nullcontext
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from copperpact import board_native as native
from copperpact.library import EdaError, Project, check_log_access


class HostProbeTests(unittest.TestCase):
    def test_log_probe_does_not_create_or_change_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "existing"
            check_log_access(path)
            self.assertFalse(path.exists())
            path.write_bytes(b"untouched")
            check_log_access(path)
            self.assertEqual(path.read_bytes(), b"untouched")

    @patch("copperpact.library.shutil.which", return_value="editor")
    def test_permission_error_never_starts_cli(self, _):
        with patch("copperpact.library._check_windows_log",
                   side_effect=lambda: check_log_access("test")), \
                patch("copperpact.library.os.open", side_effect=PermissionError), \
                patch("copperpact.library._Bridge.call") as call:
            with self.assertRaisesRegex(EdaError, "日志"):
                Project.probe_pcb()
            call.assert_not_called()

    @patch("copperpact.library.shutil.which", return_value="editor")
    @patch("copperpact.library._check_windows_log")
    def test_connected_background_service_is_insufficient(self, *_):
        info = dict(connected=True, versionMatch=True, resultChannel=None)
        with patch("copperpact.library._Bridge.call", return_value=info) as call:
            with self.assertRaisesRegex(EdaError, "结果通道"):
                Project.probe_pcb()
            call.assert_called_once_with("doctor")


def record(kind, ident, body):
    return json.dumps(dict(type=kind, id=ident)) + "||" + json.dumps(body) + "|\n"


def sample(net="P", ref="D7"):
    # Four hundred by five hundred mil, one ninety-degree pad. Copper changes
    # layer at (100, 200). The editor split the diagonal at (150, 250).
    pin = [ref, "1"]
    source = dict(source_sha256="a"*64, parts=[
        dict(ref=ref, code="item", footprint="shape", uid="identity", pins=[["1", net]])])
    board = dict(board=[0, 0, 10160, 12700], parts=[dict(ref=ref, at=[2540, 2540], rotation=0,
                 box=[2000, 1800, 3100, 3200])], pads=[dict(ref=pin[0], pin=pin[1], net=net,
                 at=[2540, 2540], size=[508, 1016], shape="rect", drill=0)],
                 lines=[[net, 1, 254, 2540, 2540, 2540, 5080],
                        [net, 2, 254, 2540, 5080, 5080, 7620]],
                 vias=[[net, 2540, 5080, 762, 381]])
    path = [0, 0, "L", 400, 0, 400, 500, 0, 500, 0, 0]
    raw = record("DOCHEAD", None, dict(docType="FOOTPRINT", uuid="shape"))
    raw += record("PAD", "pad", dict(num="1", centerX=0, centerY=0, padOffsetX=0, padOffsetY=0,
                  padAngle=90, specialPad=[], layerId=1, hole=None, plated=True, padType="NORMAL",
                  defaultPad=dict(padType="RECT", width=40, height=20)))
    raw += record("DOCHEAD", None, dict(docType="PCB", uuid="pcb"))
    raw += record("RULE", "width", dict(width=10))
    for layer in (1, 2, 11):
        raw += record("LAYER", str(layer), dict(layerId=layer, use=True))
    raw += record("COMPONENT", "dev", dict(x=100, y=100, angle=0, layerId=1,
                  locked=False, attrs={"Unique ID": "identity"}))
    label = dict(parentId="dev", key="Designator", value=ref, origin="LEFT_BOTTOM",
                 x=(2460-550*len(ref))/25.4, y=3500/25.4, layerId=3, angle=0,
                 keyVisible=False, valueVisible=True, fontSize=42, strokeWidth=7,
                 mirror=False, reverse=False, locked=False)
    raw += record("ATTR", "label", label)
    raw += record("POLY", "edge", dict(path=path, layerId=11, width=4, locked=False))
    raw += record("VIA", "via", dict(locked=False, viaType="NORMAL", netName=net, centerX=100,
                  centerY=200, viaDiameter=30, holeDiameter=15))
    lines = [["s", net, 1, 10, 100, 100, 100, 200], ["x", net, 2, 10, 150, 250, 100, 200],
             ["y", net, 2, 10, 150, 250, 200, 300]]
    for name, _, layer, width, x, y, u, v in lines:
        raw += record("LINE", name, dict(netName=net, layerId=layer, width=width, locked=False,
                      startX=x, startY=y, endX=u, endY=v))
    read = dict(labels=[dict(label, id="label")],
                items=[dict(ref=ref, id="dev", angle=0, layer=1, x=100, y=100, uid="identity",
                footprint="shape", locked=False, pads=[["1", net, "pad"]])], lines=lines,
                vias=[["via", net, 100, 200, 30, 15]], pins=deepcopy(source["parts"]),
                border=[["edge", path]], ratlines=0, drc=dict(state="passed", totalCount=0,
                failedItems=0, violations=[], groups=[dict(name=k, count=0) for k in native._GROUPS]))
    return board, source, raw.encode(), read


def archive():
    target = BytesIO()
    with ZipFile(target, "w") as z:
        header = "%FSLAX45Y45*%\n%MOMM*%\n"
        for ext in ("GTL", "GBL", "GTP", "GTS"):
            z.writestr("layer."+ext, header+"M02*")
        z.writestr("outline.GKO", "G04 Layer: BoardOutlineLayer*\n"+header+
                   "%ADD10C,0.1016*%\nG75*\nG54D10*\nG01X0Y0D02*\nG01X1016000Y0D01*\n"
                   "G01X1016000Y1270000D01*\nG01X0Y1270000D01*\nG01X0Y0D01*\nM02*")
        z.writestr("Drill_PTH_Through.DRL", ";TYPE=PLATED\nM48\nMETRIC,LZ,0000.00000\n"
                   "T01C0.38100\n%\nG05\nG90\nT01\nX2.54Y5.08\nM30")
    data = target.getvalue()
    return dict(size=len(data), data=b64encode(data).decode())


class BoardNative(unittest.TestCase):
    def test_live_blank_net_requires_exact_nc_and_complete_pad_map(self):
        blank = '["NET",""]'
        default = dict(netType=None, specialColor=None, retLine=True, differentialName=None,
                       isPositiveNet=False, equalLengthGroupName=None)
        live = record("NET", blank, default)
        selector = '["RULE_SELECTOR",["NET",""]]'
        retired = ''.join(json.dumps(dict(type=k, id=i)) + "|||\n"
                          for k, i in (("NET", blank), ("RULE_SELECTOR", selector)))

        def pad(n, uid, value):
            return record("PAD_NET", f'["PAD_NET","dev","{n}","{uid}"]',
                          dict(partitionId="", padNet=value, padLen=None, propagationDelay=None, attrsMap={}))

        for net, ref in (("IO", "X4"), ("另网", "Q58")):
            board, source, raw, read = sample(net, ref)
            named = record("NET", f'["NET","{net}"]', dict(retLine=True))
            first = pad("1", "pad", net)
            spare = pad("2", "free", "")

            def check(extra):
                items = native._components(source, read, board)
                return native._archive(raw+extra.encode(), "pcb", board, source, items, read, "edge")

            with self.assertRaises(EdaError):
                check(named+live+first)
            # Second pad is 50 mil to the right of the component origin.
            rows = raw.decode().splitlines(keepends=True)
            second = json.loads(rows[1].split("||")[1].removesuffix("|\n"))
            rows.insert(2, record("PAD", "free", dict(second, num="2", centerX=50)))
            raw = "".join(rows).encode()
            board["pads"].append(dict(board["pads"][0], pin="2", at=[3810, 2540], net=None))
            source["parts"][0]["pins"].append(["2", None])
            read["pins"][0]["pins"].append(["2", ""])
            read["items"][0]["pads"].append(["2", "", "free"])
            valid = named+live+first+spare
            self.assertEqual(len(check(valid)), 64)
            for kind in ("LINE", "VIA"):
                with self.subTest(kind=kind), self.assertRaisesRegex(EdaError, "空网铜线"):
                    check(valid+record(kind, "extra", dict(netName="")))
            for bad in (live+first+spare, named+first+spare, valid+live, valid+retired,
                        valid+record("RULE_SELECTOR", selector, {"on": True}),
                        named+live+spare, named+live+first, valid+first, valid+pad("3", "x", ""),
                        named+live+first+pad("2", "other", ""), named+live+first+pad("2", "free", net),
                        named+live+spare+pad("1", "pad", ""),
                        named+first+spare+record("NET", blank, dict(default, retLine=1)),
                        valid.replace('"isPositiveNet": false', '"isPositiveNet": 0'),
                        valid.replace('"padLen": null', '"padLen": 0'),
                        valid.replace('"padNet": ""', '"padNet": null')):
                with self.subTest(net=net, bad=bad), self.assertRaises(EdaError):
                    check(bad)
            for row, bad in ((read["pins"][0]["pins"][1], None), (read["items"][0]["pads"][1], None),
                             (source["parts"][0]["pins"][1], net)):
                previous, row[1] = row[1], bad
                with self.assertRaises(EdaError):
                    check(valid)
                row[1] = previous
            board["pads"][1]["net"] = net
            with self.assertRaises(EdaError):
                check(valid)

    def test_only_empty_net_and_its_selector_may_be_retired(self):
        board, source, raw, observed = sample()
        board["pads"][0]["net"] = "P"
        items = native._components(source, observed, board)
        def retired(kind, ident):
            return (json.dumps(dict(type=kind, id=ident)) + "|||\n").encode()
        pair = retired("NET", '["NET",""]') + retired("RULE_SELECTOR", '["RULE_SELECTOR",["NET",""]]')
        net = record("NET", '["NET","P"]', dict(retLine=True)).encode()
        def check(rows):
            native._archive(raw+rows, "pcb", board, source, items, observed, "edge")
        check(pair+net)
        for rows in (pair, pair+pair+net, retired("NET", '["NET",""]')+net,
                     pair+net+retired("NET", '["NET","S"]'),
                     pair+net+retired("RULE_SELECTOR", '["RULE_SELECTOR",["NET","P"]]')):
            with self.subTest(rows=rows), self.assertRaises(EdaError):
                check(rows)

    def test_recovery_never_invokes_write_operations(self):
        board, source, raw, observed = sample()
        project = Mock(folder=Path(self.enterContext(tempfile.TemporaryDirectory())))
        project.check_host.return_value = "4.1.128.test"
        project.opened.return_value = nullcontext()
        resume = dict(folder="drawing-old", project_sha256="a"*64, outline="edge",
                      ids={"D7":"dev"}, rules=native.digest({"width":{"width":10}}))
        ops = []

        def invoke(p, key, op):
            ops.append(op)
            return {"read":observed, "gerber":archive()}[op]

        with patch.object(native, "run_folder"), patch.object(native, "_source", return_value=(
             {"pcb":"pcb"}, source, {}, None, None)), patch.object(native, "clone", return_value=project), \
             patch.object(native, "_invoke", side_effect=invoke), patch.object(native, "_unchanged",
             return_value=raw), patch.object(native, "fingerprint", return_value="a"*64), \
             patch.object(native, "recovery", return_value=resume), patch.object(native, "_write") as write:
            with patch.object(native.Project, "probe_pcb"):
                result = native.apply("test", "a"*64, board, resume=resume)
            self.assertEqual(result["resumed_sha256"], "a"*64)
            write.assert_not_called()
        self.assertEqual(ops, ["read", "gerber"])

    def test_independent_ledger_and_split(self):
        for net, ref in (("OUT", "X2"), ("电源", "Y54")):
            board, source, raw, observed = sample(net, ref)
            items = native._components(source, observed, board)
            native._check_rules(observed)
            self.assertEqual(len(native._archive(raw, "pcb", board, source, items, observed, "edge")), 64)
            self.assertEqual(native._placement(board, items)[0][:4], ["dev", ref, 2540, 2540])

    def test_ledger_changes(self):
        for field, value in (("uid", "oops"), ("x", 101), ("angle", 90), ("layer", 2),
                             ("footprint", "other"), ("locked", True), ("pads", [["1", "Q", "pad"]])):
            board, source, _, observed = sample()
            observed["items"][0][field] = value
            with self.subTest(field=field), self.assertRaises(EdaError):
                native._components(source, observed, board)

    def test_stored_board_changes(self):
        board, source, raw, observed = sample()
        items = native._components(source, observed, board)
        for field, value in (("viaDiameter", 31), ("holeDiameter", 14), ("centerY", 201),
                             ("layerId", 2), ("width", 13), ("startY", 102), ("padAngle", 0)):
            damaged = raw.replace(('"' + field + '": ').encode(), ('"' + field + '": '+str(value)+
                                  ', "old": ').encode())
            with self.subTest(field=field), self.assertRaises(EdaError):
                native._archive(damaged, "pcb", board, source, items, observed, "edge")

    def test_overlap_missing_rules_and_cut(self):
        board, source, raw, observed = sample()
        items = native._components(source, observed, board)
        observed["lines"].append(observed["lines"][-1])
        with self.assertRaises(EdaError):
            native._archive(raw, "pcb", board, source, items, observed, "edge")
        observed["lines"] = observed["lines"][:2]
        with self.assertRaises(EdaError):
            native._archive(raw, "pcb", board, source, items, observed, "edge")
        observed["ratlines"] = 1
        with self.assertRaises(EdaError):
            native._check_rules(observed)
        observed["ratlines"] = 0
        observed["drc"]["groups"].pop()
        with self.assertRaises(EdaError):
            native._check_rules(observed)

    def test_native_outline_and_drill(self):
        board, *_ = sample()
        result = archive()
        self.assertEqual(len(native._gerber(result, board)), result["size"])
        for dim in ("board", "vias"):
            bad = deepcopy(board)
            if dim == "board":
                bad["board"][2] += 1
            else:
                bad["vias"][0][4] += 1
            with self.subTest(dim=dim), self.assertRaises(EdaError):
                native._gerber(result, bad)

    @patch.object(native.Project, "probe_pcb", new=lambda: None)
    def test_failed_native_rules_do_not_export_or_retry(self):
        board, source, raw, observed = sample()
        project = Mock(folder=Path(self.enterContext(tempfile.TemporaryDirectory())))
        project.check_host.return_value = "4.1.128.test"
        project.opened.return_value = nullcontext()
        observed["drc"]["failedItems"] = 1
        calls = []

        def invoke(p, key, op, **kwargs):
            calls.append(op)
            return {"import": observed, "place": dict(outline="edge"), "vias": dict(ids=["hole"]),
                    "lines": dict(ids=["x", "y"]), "read": observed}[op]

        with patch.object(native, "run_folder"), patch.object(native, "_source", return_value=(
             {"pcb": "pcb"}, source, {}, None, None)), patch.object(native, "clone", return_value=project), \
             patch.object(native, "_invoke", side_effect=invoke), patch.object(native, "_unchanged",
             return_value=raw), patch.object(native, "fingerprint", return_value="a"*64):
            with self.assertRaisesRegex(EdaError, "DRC"):
                native.apply("test", "a"*64, board)
        self.assertEqual(calls, ["import", "place", "vias", "lines", "read"])
        self.assertTrue((project.folder/"native-readback.json").is_file())
        self.assertFalse((project.folder/"Gerber.zip").exists())
        self.assertFalse((project.folder/"native-report.json").exists())

    @unittest.skipUnless(shutil.which("node"), "Node.js required for the board adapter")
    def test_packaged_bridge_units_and_wrong_page(self):
        probe = r"""
const entry = require("node:fs").readFileSync("copperpact/board_native.js", "utf8");
const bridge = new (async function(){}).constructor("eda", "__CLI__", entry);
const assert = require("node:assert/strict");
const calls = [], yes = () => true, id = () => ({getState_PrimitiveId:()=> "x"});
const eda = {
  dmt_Project:{waitForReady:yes}, dmt_Board:{getAllBoardsInfo:()=>[
    {pcb:{uuid:"pcb"}, schematic:{page:[{uuid:"sheet"}]}}]},
  dmt_EditorControl:{openDocument:yes,waitForDocumentReady:yes,activateDocument:yes},
  pcb_Document:{save:yes},
  pcb_PrimitiveVia:{create:(...args)=>{calls.push(args);return id()}},
  pcb_PrimitiveLine:{create:(...args)=>{calls.push(args);return id()}}
};
(async()=>{
  const args={pcb:"pcb",page:"other",op:"vias",rows:[["wire",2540,5080,762,381]]};
  assert.match((await bridge(eda,{args})).failure,/identity/);
  assert.equal(calls.length,0);
  args.page="sheet";
  assert.deepEqual((await bridge(eda,{args})).ids,["x"]);
  args.op="lines";
  args.rows=[["wire",2,254,2540,5080,5080,7620]];
  assert.deepEqual((await bridge(eda,{args})).ids,["x"]);
  assert.deepEqual(calls,[["wire",100,200,15,30],["wire",2,100,200,200,300,10,false]]);
})();
"""
        result = subprocess.run(["node", "-"], cwd=Path(__file__).resolve().parents[1], input=probe,
                                capture_output=True, encoding="utf8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
