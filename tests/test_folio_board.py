"""Multi-page only. No projects or external catalog."""
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from copperpact import folio_board as flow
from copperpact.library import EdaError


def candidate(name="IO_A"):
    pads = [dict(ref=f"P{i}", pin="5", at=[x,3000], net=name, drill=0,
                 bbox=[x-250,2750,x+250,3250]) for i,x in enumerate((3000,8000))]
    return dict(unit="um", board=[0,0,12000,12000], pads=pads,
                rules=dict(width=120, edge=300, clearance=120, mask=40,
                           bridge=dict(diameter=600,drill=300,clearance=120,ring=120)),
                lines=[[name,1,150,3000,3000,5000,3000],[name,1,200,5000,3000,8000,3000]],
                vias=[], keepouts=[], holes={"mount":[3000,9000,1100]}, release_allowed=False)


class Board(unittest.TestCase):
    def test_sdk_hole_details_do_not_override_embedded_geometry(self):
        pcb = dict(pads=[dict(ref="X1", pin="3", at=[2540,5080], net="BUS", drill=635)])
        items = {"X1":dict(id="c", pads=[["3","BUS","p"]])}
        pin = ["X1","3","BUS",100,200,0,12,["ELLIPSE",60,60],["ROUND",25],0,True,"c","cp"]
        flow._lands(pcb, items, dict(lands=[pin]))
        for field, bad in ((8,None), (8,["SLOT",25,25]), (8,["ROUND",20]), (10,False)):
            altered = list(pin)
            altered[field] = bad
            with self.assertRaises(EdaError):
                flow._lands(pcb, items, dict(lands=[altered]))
        pin[6] = 1
        pcb["pads"][0]["drill"] = 0
        live = dict(lands=[pin])
        flow._lands(pcb, items, live)
        self.assertEqual(flow._hole_conflicts(live), [
            dict(ref="X1", pin="3", layer=1, expected_drill_um=0, sdk_hole_mil=["ROUND",25])])
        pin[8] = None
        self.assertEqual(flow._hole_conflicts(live), [])

    def test_embedded_holes_are_bound_by_id_and_owner(self):
        src = dict(parts=[dict(ref="U8", footprint="f", pins=[["EP","RET"]])],
                   footprints={"f":{"vias":[dict(centerX=10, centerY=0, holeDiameter=8,
                                                    viaDiameter=16, viaType="NORMAL", via_id="v",
                                                    netName="")]}})
        b = dict(parts=[dict(ref="U8",at=[3000,2000],rotation=90)],
                 pads=[dict(ref="U8",pin="EP",drill=0,shape="rect",at=[3000,2000],size=[1000,1200])])
        actual = dict(items=[dict(ref="U8",id="part",pads=[["EP","RET","p"],["v","RET","v"]])])
        normal, extra = flow._bindings(src,b,actual)
        self.assertEqual(normal["items"][0]["pads"], [["EP","RET","p"]])
        self.assertEqual(extra['["PAD_NET","part","v","v"]']["padNet"],"RET")
        for bad in ([], [["v","OTHER","v"]], [["v","RET","unknown"]]):
            row = deepcopy(actual)
            row["items"][0]["pads"][1:] = bad
            with self.assertRaises(EdaError):
                flow._bindings(src,b,row)

    def test_width_changes_and_branches(self):
        for net in ("IO-B", "sign"):
            b = candidate(net)
            b["lines"].append([net,1,150,4500,3000,4500,4400])
            b["vias"] = [[net,4500,4400,600,300]]
            with self.assertRaises(EdaError):
                flow._review(b)
            b["lines"].append([net,2,150,4500,4400,6000,4400])
            flow._review(b)
            b["lines"][1][3] += 400
            with self.assertRaises(EdaError):
                flow._review(b)

    def test_preflight_rejects_mismatch(self):
        for key, value in (("lines", [["unknown",1,150,3000,3000,8000,3000]]),
                           ("keepouts", [[4000,2000,5000,4000]]),
                           ("holes", {"mount":[4500,3000,2000]}),
                           ("vias", [["IO_A",4500,3000,500,300]]), ("blocked", [["incomplete"]])):
            with self.subTest(key=key), self.assertRaises(EdaError):
                flow._review(dict(candidate(), **{key:value}))

    def test_no_write_on_stale_confirmation(self):
        with patch.object(flow,"run_folder"), patch.object(flow,"_prepare",return_value=({},{"approval":"v2"})),\
                patch.object(flow,"restore") as restore:
            with self.assertRaises(EdaError):
                flow.apply("inputs",{},candidate(),approval="old")
            restore.assert_not_called()

    def test_mounting_requires_unplated_matching_holes(self):
        h = {"holes":{"hole":[2540,5080,1270]}}
        ok = dict(holes=[["xy",100,200,50]], holeDetails=[
            ["xy","hole",12,"",False,["ELLIPSE",50,50],["ROUND",50],False]])
        flow._holes(h,ok,["xy"])
        for i,v in ((0,"other"),(1,"bad"),(2,1),(3,"supply"),(4,True),(5,["ELLIPSE",51,50]),
                    (6,["SLOT",50,75]),(7,True)):
            wrong = deepcopy(ok)
            wrong["holeDetails"][0][i]=v
            with self.assertRaises(EdaError):
                flow._holes(h,wrong,["xy"])

    @unittest.skipUnless(shutil.which("node"), "Node required")
    def test_editor_checks_each_page_before_import(self):
        script = """
const entry = require("node:fs").readFileSync("copperpact/board_native.js","utf8");
const bridge = new (async function(){}).constructor("eda","__CLI__",entry);
const assert = require("node:assert/strict");
const board = {pcb:{uuid:"c"},schematic:{uuid:"s",page:[{uuid:"a"},{uuid:"b"}]}};
let calls=0;
const eda={dmt_Project:{waitForReady:()=>true},dmt_Board:{getAllBoardsInfo:()=>[board]},
           dmt_EditorControl:{openDocument:()=>{calls++;return false}}};
(async()=>{
 const a={pages:["b","a"],pcb:"c",schematic:"s",op:"import"};
 for(const change of [{pages:["a"]},{pages:["b","b"]},{pages:["a","else"]},{page:"a"},
                      {pcb:"e"},{schematic:"another"}]){
   assert.match((await bridge(eda,{args:{...a,...change}})).failure,/identity/);
 }
 assert.equal(calls,0);
 assert.match((await bridge(eda,{args:a})).failure,/open PCB/);
 assert.equal(calls,1);
})();
"""
        subprocess.run(["node","-"],cwd=Path(__file__).resolve().parents[1],
                       input=script,text=True,check=True,timeout=12)
