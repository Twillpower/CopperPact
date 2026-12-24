"""Independent quarter-turn and label controls. The editor is never invoked."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from copperpact import board_native as native
from copperpact.library import EdaError
from tests.test_board_native import record, sample


# Hand-rotated local (+20, -10) mil from a (100, 100) mil origin.
# The pad has already been turned 90 degrees within the footprint.
_EXPECTED = {0: ([3048, 2286], [508, 1016]), 90: ([2794, 3048], [1016, 508]),
             180: ([2032, 2794], [508, 1016]), 270: ([2286, 2032], [1016, 508])}


def fixture(angle, shape="OVAL", ref="XY4", *, zero=False):
    board, source, template, read = sample("sense", ref)
    board.update(unit="um", lines=[], vias=[])
    board["parts"][0].update(rotation=angle, side="Top", box=[1200, 1200, 3900, 3900],
                             uid="identity", code="item", footprint="public-id")
    at, size = _EXPECTED[angle]
    w = 20 if shape == "ELLIPSE" else 40
    board["pads"][0].update(at=at.copy(), shape="circle" if w == 20 else shape.lower(),
                            size=[508, 508] if w == 20 else size.copy())
    read.update(lines=[], vias=[])
    read["items"][0]["angle"] = -90 if angle == 270 else angle
    read["labels"][0]["y"] = 4200/25.4
    geometry = {(ref, "1"): ["1", shape, "NORMAL", True, 20, -10, 90, w, 20, [1]]}
    rows = []
    for _, kind, key, row in native._records(template):
        if kind in ("LINE", "VIA"):
            continue
        if kind == "PAD":
            row.update(centerX=20, centerY=-10, defaultPad=dict(padType=shape, width=w, height=20))
            if zero:
                row["hole"] = dict(holeType="ROUND", width=0, height=0)
        elif kind == "COMPONENT":
            row["angle"] = angle
        elif kind == "ATTR":
            row["y"] = 4200/25.4
        rows.append(record(kind, key, row))
    return board, source, "".join(rows).encode(), read, geometry


def check(board, source, raw, read, geometry):
    items = native._components(source, read, board)
    return native._archive(raw, "pcb", board, source, items, read, "edge", geometry=geometry)


class Orientation(unittest.TestCase):
    def test_asymmetric_pad_and_orientation_on_both_readbacks(self):
        for angle in _EXPECTED:
            for shape in ("OVAL", "RECT", "ELLIPSE"):
                with self.subTest(angle=angle, shape=shape):
                    board, source, raw, read, geometry = fixture(angle, shape)
                    self.assertEqual(len(check(board, source, raw, read, geometry)), 64)
                    self.assertEqual(native._placement(board, {"XY4": {"id": "dev"}}),
                                     [["dev", "XY4", 2540, 2540, 810, 4200, 42, 7, angle]])
                    if angle:
                        with self.assertRaises(EdaError):
                            native._components(source, read)
                    # A pad rotated about the board origin would miss the expected target.
                    board["pads"][0]["at"][1] += 1
                    with self.assertRaises(EdaError):
                        check(board, source, raw, read, geometry)

    def test_preflight_binds_geometry_to_reopened_source(self):
        board, source, raw, _, geometry = fixture(90, ref="R8", zero=True)
        job = dict(project_id="proj")
        obs = dict(reopened=True, page="sheet", project_id="proj", input_sha256=native.digest(job),
                   parts=[dict(ref="R8", uid="identity", code="item", pins=["sense"],
                               footprint="public-id", local_footprint="shape", geometry=list(geometry.values()))])
        profile = dict(boards={"b": {}}, schematics={"s": {}}, sheets={"sheet": {}},
                       pcbs={"pcb": {"board": "b"}})
        files = {"Circuit.eprj3": json.dumps(dict(profile=profile)).encode(),
                 "page.esch2": b"".join(raw.splitlines(keepends=True)[:2]),
                 "empty.epcb2": (record("DOCHEAD", None, dict(docType="PCB", uuid="pcb")) +
                                 record("META", "index", dict(board="b"))).encode()}
        sha = source["source_sha256"]
        with patch.object(native, "sheet_snapshot", return_value=(job, obs, None, sha)), \
                patch.object(native, "files_of", return_value=files):
            native.preflight("unused", sha, board)
            for key, value in (("side", "Bottom"), ("rotation", 270), ("rotation", 450),
                               ("rotation", 90.0), ("rotation", True)):
                changed = deepcopy(board)
                changed["parts"][0][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(EdaError):
                    native.preflight("unused", sha, changed)
            obs["parts"][0]["geometry"][0][-1] = [1, 2]
            with self.assertRaises(EdaError):
                native.preflight("unused", sha, board)

    def test_zero_placeholder_is_not_a_drill_or_slot(self):
        board, source, raw, read, geometry = fixture(180, zero=True)
        check(board, source, raw, read, geometry)
        with self.assertRaises(EdaError):
            native._pads(raw, board, source)
        for before, after in ((b'"ROUND"', b'"SLOT"'), (b'"width": 0', b'"width": 1'),
                              (b'"layerId": 1', b'"layerId": 12'),
                              (b'"width": 0, "height": 0', b'"width": 0.001, "height": 0.001'),
                              (b'"plated": true', b'"plated": false'),
                              (b'"padOffsetY": 0', b'"padOffsetY": -0.1')):
            with self.subTest(change=after), self.assertRaises(EdaError):
                check(board, source, raw.replace(before, after, 1), read, geometry)

    def test_round_hole_oblong_pad_and_non_circular_ellipse(self):
        board, source, raw, read, geometry = fixture(270, zero=True)
        board["pads"][0]["drill"] = 254
        geometry["XY4", "1"][-1] = [1, 2, *range(15, 47)]
        raw = raw.replace(b'"layerId": 1', b'"layerId": 12', 1)
        raw = raw.replace(b'"width": 0, "height": 0', b'"width": 10, "height": 10', 1)
        check(board, source, raw, read, geometry)
        board, source, raw, read, geometry = fixture(90, "ELLIPSE")
        geometry["XY4", "1"][7] = 20.001
        raw = raw.replace(b'"width": 20', b'"width": 20.001', 1)
        with self.assertRaises(EdaError):
            check(board, source, raw, read, geometry)

    def test_wrong_angles_labels_and_ownership(self):
        board, source, raw, read, geometry = fixture(270)
        for before, after in ((b'"angle": 270', b'"angle": 90'), (b'"fontSize": 42', b'"fontSize": 30'),
                              (b'"parentId": "dev"', b'"parentId": "other"'),
                              (b'"strokeWidth": 7', b'"strokeWidth": 5'),
                              (b'"origin": "LEFT_BOTTOM"', b'"origin": "CENTER"')):
            with self.subTest(change=after), self.assertRaises(EdaError):
                check(board, source, raw.replace(before, after, 1), read, geometry)
        for field, new in (("x", 20), ("angle", 90), ("mirror", True), ("fontSize", 41),
                           ("valueVisible", False), ("id", "other"), ("layerId", 4), ("reverse", True)):
            changed = deepcopy(read)
            changed["labels"][0][field] = new
            with self.subTest(field=field), self.assertRaises(EdaError):
                check(board, source, raw, changed, geometry)
        for angle in (90, -89.99999, False):
            changed = deepcopy(read)
            changed["items"][0]["angle"] = angle
            with self.assertRaises(EdaError):
                check(board, source, raw, changed, geometry)
        del read["labels"]
        with self.assertRaises(EdaError):
            check(board, source, raw, read, geometry)

    def test_old_anchor_kept_exclusively_during_recovery(self):
        board, source, raw, read = sample()
        old = dict(read.pop("labels")[0], x=1890/25.4, y=3450/25.4, fontSize=30, strokeWidth=5)
        attrs = {"label": old}
        items = native._components(source, read, board)
        native._designators(board, items, attrs, read, True)
        with self.assertRaises(EdaError):
            native._designators(board, items, attrs, read, False)
        old.update(fontSize=42, strokeWidth=7)
        with self.assertRaises(EdaError):
            native._designators(board, items, attrs, read, True)

    @unittest.skipUnless(shutil.which("node"), "Node.js required for bridge mock")
    def test_bridge_moves_quarter_turn_and_keeps_text_horizontal(self):
        script = r"""
const entry = require("node:fs").readFileSync("copperpact/board_native.js", "utf8");
const bridge = new (async function(){}).constructor("eda", "__CLI__", entry);
const assert = require("node:assert/strict");
const args = {op:"place", pcb:"pcb", page:"s", board:[0,0,25400,25400],
              points:[["dev","Q7",2540,5080,7620,10160,42,7,270]]};
const yes = () => true, empty = () => [], calls = [];
const state = o => Object.fromEntries(Object.keys(o).map(k => ["getState_"+k,()=>o[k]]));
const comp = state({PrimitiveId:"dev",Designator:"Q7",PrimitiveLock:false,Layer:1,Rotation:0,
                    X:100,Y:200,Pads:[],Footprint:{uuid:"fp"},UniqueId:"uid"});
const attr = state({PrimitiveId:"tag",Key:"Designator",Value:"Q7",ParentPrimitiveId:"dev",
  PrimitiveLock:false,ValueVisible:true,KeyVisible:false,Layer:3,Rotation:0,Mirror:false,
  Reverse:false,FontSize:42,LineWidth:7,X:300,Y:400});
const eda = {dmt_Project:{waitForReady:yes}, dmt_Board:{getAllBoardsInfo:()=>[
  {pcb:{uuid:"pcb"},schematic:{page:[{uuid:"s"}]}}]},
  dmt_EditorControl:{openDocument:yes,waitForDocumentReady:yes,activateDocument:yes},
  pcb_Document:{save:yes,getRatlines:()=>({total:0})}, pcb_Drc:{checkDetailed:()=>({})},
  pcb_PrimitiveComponent:{getAll:()=>[comp],get:()=>state({Layer:1,Rotation:-90}),
    modify:(k,v)=>calls.push([k,v])},
  pcb_PrimitiveAttribute:{getAll:()=>[attr],modify:(k,v)=>calls.push([k,v])},
  pcb_MathPolygon:{createPolygon:yes},pcb_PrimitivePolyline:{getAll:empty,
    create:()=>state({PrimitiveId:"edge"})},pcb_PrimitiveLine:{getAll:empty},
  pcb_PrimitiveRegion:{getAll:empty},pcb_PrimitiveVia:{getAll:empty},
  pcb_ManufactureData:{getNetlistFile:()=>({text:()=>'{"components":{}}'})}};
(async()=>{
  assert.deepEqual(await bridge(eda,{args}),{outline:"edge"});
  assert.deepEqual(calls,[["dev",{x:100,y:200,rotation:270}],
    ["tag",{x:300,y:400,rotation:0,fontSize:42,lineWidth:7}]]);
  args.points[0][8] = 45;
  assert.match((await bridge(eda,{args})).failure,/changed/);
  assert.equal(calls.length,2);
  args.points[0][8] = 270;
  args.points[0][6] = 74;
  assert.match((await bridge(eda,{args})).failure,/changed/);
  args.designatorMil = 73;
  assert.match((await bridge(eda,{args})).failure,/changed/);
  args.designatorMil = 101;
  assert.match((await bridge(eda,{args})).failure,/size/);
  assert.equal(calls.length,2);
  args.designatorMil = 74;
  assert.deepEqual(await bridge(eda,{args}),{outline:"edge"});
  assert.equal(calls.at(-1)[1].fontSize,74);
  delete args.designatorMil;
  args.op = "read";
  const result = await bridge(eda,{args});
  assert.deepEqual(result.labels,[{id:"tag",parentId:"dev",key:"Designator",value:"Q7",
    keyVisible:false,valueVisible:true,layerId:3,x:300,y:400,angle:0,mirror:false,reverse:false,
    fontSize:42,strokeWidth:7,locked:false}]);
})();
"""
        run = subprocess.run(["node", "-"], input=script, cwd=Path(__file__).resolve().parents[1],
                             text=True, encoding="utf8", capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
