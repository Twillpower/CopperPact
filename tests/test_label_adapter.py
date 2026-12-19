"""Run the packaged JavaScript against an offline editor with one shared NET."""
from pathlib import Path
import shutil
import subprocess
import unittest


PROBE = r"""
const assert = require("node:assert/strict");
const source = require("node:fs").readFileSync("copperpact/sheet.js","utf8");
const script = new (require("node:vm").Script)("(async()=>{\n"+source+"\n})()");

async function trial(fault, expected, failure) {
  const ids = {A:"first", B:"second"};
  const moves = Object.entries(ids).map(([ref,id],i)=>({
    ref,id,old:[80+i*110,200],at:[85+i*110,215],
    wires:[{id:"w",net:"OUT",old:i?[170,200,100,200]:[100,200,170,200],
      line:i?[175,215,105,215]:[105,215,175,215],
      label:{id:"attr",old:[120,200],at:[125,215]}}]
  }));
  const second = moves[1].wires[0];
  if (fault==="different") second.label.id="other";
  if (fault==="coord-conflict") second.label={id:"attr",old:[115,200],at:[120,215]};
  if (fault==="repeat") moves[0].wires.push(moves[0].wires[0]);
  if (fault==="reused") moves[0].wires.push({...moves[0].wires[0],id:"other"});
  if (fault==="missing") delete second.label;
  if (fault==="single") moves[1].wires=[];
  if (fault==="shift") moves[1].at[0]+=5;
  if (fault==="offset") for (const m of moves) m.wires[0].label.at[0]+=5;
  const parts = moves.map(m=>({id:m.id,ref:m.ref,at:m.old}));
  const attr = {PrimitiveId:"attr",ParentPrimitiveId:"w",Key:fault==="native"?"Name":"NET",Value:"OUT",
    ValueVisible:true,KeyVisible:false,X:120,Y:200,Rotation:0,AlignMode:3};
  if (fault==="stale") attr.X+=5;
  if (fault==="owner") attr.ParentPrimitiveId="other";
  if (fault==="name") attr.Value="CHANGED";
  if (fault==="hidden") attr.ValueVisible=false;
  let line=[170,200,100,200], pending;
  const events=[];
  function queue(name, apply) {
    assert.equal(pending,undefined);
    events.push(name);
    pending=apply;
    return {};
  }
  const ready=()=>true;
  const eda={
    dmt_Project:{getCurrentProjectInfo:()=>({uuid:"test"})},
    dmt_Board:{getAllBoardsInfo:()=>[{schematic:{page:[{uuid:"page"}]}}]},
    dmt_EditorControl:{openDocument:ready,waitForDocumentReady:ready,activateDocument:ready},
    sch_Document:{
      waitForAllDocsConsistent(){pending?.();pending=undefined;return {ok:true}},
      save(){events.push("save");return true}
    },
    sch_SourceDocument:{waitForPersistReady:()=>({ok:true})},
    sch_PrimitiveComponent:{
      getAll:()=>parts.map(p=>({getState_PrimitiveId:()=>p.id,getState_Designator:()=>p.ref,
        getState_X:()=>p.at[0],getState_Y:()=>p.at[1]})),
      modify:(id,{x,y})=>queue(id,()=>{
        parts.find(p=>p.id===id).at=[x,y];
        if (fault==="follow-wire" && id==="second") line=[175,215,105,215];
        if (fault==="late-change") attr.X-=5;
      })
    },
    sch_PrimitiveWire:{
      getAll:()=>[{getState_PrimitiveId:()=>"w",getState_Line:()=>line,getState_Net:()=>"OUT"}],
      modify:(id,options)=>queue(id,()=>{
        assert.equal(options.net,"OUT");
        line=options.line;
        if (fault==="follow-label") Object.assign(attr,{X:125,Y:215});
        if (fault==="replaced") attr.PrimitiveId="new";
        if (fault==="detached") attr.ParentPrimitiveId="";
        if (fault==="drift") attr.X+=5;
      })
    },
    sch_PrimitiveAttribute:{
      getAll(id){
        assert.equal(id,"w");
        const field=Object.fromEntries(Object.entries(attr).map(([k,v])=>["getState_"+k,()=>v]));
        return fault==="duplicate" ? [field,field] : [field];
      },
      modify(id,options){
        assert.deepEqual({...options},{x:125,y:215});
        if (fault==="failed") return false;
        return queue(id,()=>{
          if (fault!=="ignored") Object.assign(attr,{X:options.x,Y:options.y});
          if (fault==="rotated") attr.Rotation=90;
        });
      }
    }
  };
  const result=await script.runInNewContext({eda,__CLI__:{args:{action:"move",ids,moves}}});
  assert.deepEqual(events,expected,fault+" "+JSON.stringify(result));
  if (failure) assert.match(result.failure,/label|conflicting wire/i,fault);
  else {
    assert.equal(result.page,"page",fault);
    assert.deepEqual([attr.X,attr.Y],[125,215]);
  }
}
"""


@unittest.skipUnless(shutil.which("node"), "Node.js required for the JavaScript adapter")
class LabelAdapterTests(unittest.TestCase):
    def probe(self, cases):
        result = subprocess.run(["node", "-"], cwd=Path(__file__).resolve().parents[1],
                                input=PROBE + "\n(async()=>{" + cases + "})();",
                                capture_output=True, encoding="utf8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_one_update_after_both_ends_and_automatic_follow(self):
        self.probe("""
          await trial("normal", ["first","second","w","attr","save"]);
          await trial("native", ["first","second","w","attr","save"]);
          await trial("follow-wire", ["first","second","attr","save"]);
          await trial("follow-label", ["first","second","w","save"]);
        """)

    def test_conflicts_and_stale_labels_block_all_writes(self):
        self.probe("""
          for (const fault of ["different","coord-conflict","repeat","reused","missing","single","shift","offset",
                               "stale","owner","name","hidden","duplicate"])
            await trial(fault, [], true);
        """)

    def test_lost_identity_or_failed_move_blocks_save(self):
        self.probe("""
          await trial("late-change", ["first","second"], true);
          for (const fault of ["replaced","detached","drift","failed"])
            await trial(fault, ["first","second","w"], true);
          for (const fault of ["ignored","rotated"])
            await trial(fault, ["first","second","w","attr"], true);
        """)
