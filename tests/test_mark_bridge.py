"""Exercise the packaged bridge against an in-memory EDA substitute."""

from pathlib import Path
import shutil
import subprocess
import unittest


MOCK = r"""
const assert = require("node:assert/strict");
const source = require("node:fs").readFileSync("copperpact/board_native.js", "utf8");
const invoke = new (async function(){}).constructor("eda", "__CLI__", source);
const state = values => Object.fromEntries(Object.keys(values).map(k=>["getState_"+k,()=>values[k]]));
const yes = () => true, empty = () => [];
const base = {page:"sheet", pcb:"test", op:"place", board:[0,0,25400,12700],
              points:[["unit","X7",2540,5080,2540,7620,42,7,0]]};
const first = [150,5080,2540,7620,5080], second = [250,7620,5080,7620,2540];
function probe(opts={}) {
  const writes = [], paths = [], reads = [], polys = new Map([[11,[]],[3,[]]]);
  const polygon = src => ({getSource:()=>src});
  const unit = state({PrimitiveId:"unit",Designator:"X7",Layer:1,Rotation:0,UniqueId:"uid",X:100,Y:200,
    PrimitiveLock:!!opts.locked,Footprint:{uuid:"pkg"},Pads:[]});
  const label = state({PrimitiveId:"attr",Key:"Designator",Value:"X7",ParentPrimitiveId:"unit",
    PrimitiveLock:false,ValueVisible:true,KeyVisible:false,Layer:3,Rotation:0,Mirror:false,
    Reverse:false,FontSize:42,LineWidth:7,X:100,Y:300});
  const eda = {
    dmt_Project:{waitForReady:yes},
    dmt_Board:{getAllBoardsInfo:()=>[{pcb:{uuid:"test"},schematic:{page:[{uuid:"sheet"}]}}]},
    dmt_EditorControl:{openDocument:yes,waitForDocumentReady:yes,activateDocument:yes},
    pcb_ManufactureData:{getNetlistFile:()=>({text:()=>'{"components":{}}'})},
    pcb_Document:{save:()=>{writes.push("save");return !opts.failSave},getRatlines:()=>({total:0})},
    pcb_Drc:{checkDetailed:()=>({})},
    pcb_PrimitiveComponent:{getAll:()=>[unit],get:()=>unit,modify:()=>writes.push("move")},
    pcb_PrimitiveAttribute:{getAll:()=>[label],modify:()=>writes.push("label")},
    pcb_PrimitiveLine:{getAll:empty},pcb_PrimitiveVia:{getAll:empty},pcb_PrimitiveRegion:{getAll:empty},
    pcb_MathPolygon:{createPolygon:src=>{
      paths.push(src);
      if (opts.convert && src.length===5) return opts.convert(src);
      return paths.length===opts.badPath ? undefined : polygon(src);
    }},
    pcb_PrimitivePolyline:{
      getAll:(net,layer)=>{
        reads.push([net,layer]);
        const all = [...polys.values()].flat();
        if (layer===undefined) return all;
        if (opts.skew && layer===3 && all.length)
          return polys.get(layer).map((p,i)=>({...p,getState_Polygon:all[i].getState_Polygon}));
        return polys.get(layer);
      },
      create:async (net,layer,poly,width,locked)=>{
        const rows = polys.get(layer);
        const uid = layer===11 ? "border" : opts.ids ? opts.ids[rows.length] : "mark"+rows.length;
        writes.push([net,layer,poly.getSource(),width,locked]);
        if (uid===undefined) return undefined;
        const item = state({PrimitiveId:uid,Polygon:poly,Layer:layer});
        rows.push(item);
        return item;
      }
    }
  };
  return {writes,reads,polys,call:args=>invoke(eda,{args:{...base,...args}})};
}
"""


@unittest.skipUnless(shutil.which("node"), "Node.js required for mark bridge tests")
class MarkBridge(unittest.TestCase):
    def js(self, body):
        script = MOCK+"\n(async()=>{\n"+body+"\n})().catch(e=>{console.error(e);process.exitCode=1});"
        result = subprocess.run(["node", "-"], input=script, encoding="utf8", timeout=15,
                                cwd=Path(__file__).resolve().parents[1], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_order_units_layer_and_reopen_readback(self):
        self.js(r"""
        const p=probe({skew:true});
        assert.deepEqual(await p.call({marks:[first,second]}), {outline:"border",marks:["mark0","mark1"]});
        assert.deepEqual(p.writes, [
          ["",11,[0,0,"L",1000,0,1000,500,0,500,0,0],4,false],"move","label",
          ["",3,[200,100,"L",300,200],150/25.4,false],
          ["",3,[300,200,"L",300,100],250/25.4,false],"save"]);
        p.polys.get(3).reverse();
        const result = await p.call({op:"read",withMarks:true});
        assert.equal(result.failure,undefined);
        assert.deepEqual(result.marks,[["mark1",[300,200,"L",300,100]],
                                       ["mark0",[200,100,"L",300,200]]]);
        assert.equal(result.border[0][0],"border");
        assert.deepEqual(p.reads,[[undefined,11],[undefined,3],[undefined,undefined]]);
        assert.equal(p.writes.length,6);
        """)

    def test_marks_opt_in_and_limit(self):
        self.js(r"""
        const p=probe();
        assert.deepEqual(await p.call({}),{outline:"border"});
        for (const request of [{op:"read"},{op:"read",withMarks:false}]) {
          const result = await p.call(request);
          assert.equal(result.failure,undefined);
          assert.equal("marks" in result,false);
        }
        assert.equal(p.reads.some(([,layer])=>layer===3),false);
        const variable=Array.from({length:128},(_,i)=>[171,501+i*190,750,501+i*190,1201]);
        assert.equal((await probe().call({marks:variable})).marks.length,128);
        """)

    def test_validate_every_stroke_before_any_write(self):
        self.js(r"""
        const bad = [null,{},true,[],[first,first],[first,[240,7620,5080,5080,2540]],
          [first,[180,1,2,3]],[first,[180,300,400,500,600,700]],
          [first,[149,800,900,800,701]],[first,[251,800,900,800,701]],
          [first,[180,800,900,800,900]],[first,[180,90,900,800,700]],
          [first,[180,800,900,800,12611]],[first,[180,800,900,25311,700]],
          [first,[180,800,900,800,700.5]],[first,[180,800,900,800,"701"]],
          [first,[180,800,900,true,701]],[first,[180,800,900,Infinity,701]],
          Array.from({length:129},(_,i)=>[160,600,400+i,900,400+i])];
        for (const marks of bad) {
          const p=probe();
          assert.match((await p.call({marks})).failure,/mark/);
          assert.deepEqual(p.writes,[]);
        }
        for (const opts of [{badPath:2},{locked:true}]) {
          const p=probe(opts);
          assert.ok((await p.call({marks:[first,second]})).failure);
          assert.deepEqual(p.writes,[]);
        }
        """)

    def test_stale_artwork_wrong_operation_or_identity(self):
        self.js(r"""
        const p=probe();
        p.polys.get(3).push(state({PrimitiveId:"prior"}));
        assert.match((await p.call({marks:[first]})).failure,/existing/);
        for (const args of [{marks:[first],op:"import"},{op:"read",withMarks:1},
                            {marks:[first],page:"different"},{marks:[first],board:[0,0,1]}]) {
          assert.ok((await p.call(args)).failure);
        }
        assert.deepEqual(p.writes,[]);
        """)

    def test_open_line_may_reverse_but_not_close_or_move(self):
        self.js(r"""
        const p=probe({convert:src=>({getSource:()=>[300,200,"L",5080.05/25.4,100]})});
        assert.deepEqual(await p.call({marks:[first]}),{outline:"border",marks:["mark0"]});
        for (const convert of [src=>({}),src=>({getSource:()=>[...src,200,100]}),
             src=>({getSource:()=>[300,200,"L",5080.051/25.4,100]}),
             src=>({getSource:()=>[200,100,"L",200,300]}),
             src=>({getSource:()=>[300,200,"ARC",200,100]})]) {
          const bad=probe({convert});
          assert.match((await bad.call({marks:[first]})).failure,/mark polygon/);
          assert.deepEqual(bad.writes,[]);
        }
        p.polys.get(3)[0] = state({PrimitiveId:"mark0",Polygon:{},Layer:3});
        assert.match((await p.call({op:"read",withMarks:true})).failure,/missing mark polygon/);
        """)

    def test_read_requires_one_border_distinct_strokes_and_known_layers(self):
        self.js(r"""
        for (const change of [
          p=>p.polys.get(11).pop(),
          p=>p.polys.get(3).pop(),
          p=>p.polys.get(3).push(p.polys.get(3)[0]),
          p=>p.polys.get(3)[0].getState_Layer=()=>4,
          p=>p.polys.get(3)[0].getState_PrimitiveId=()=>"border",
          p=>p.polys.get(3)[0].getState_Polygon=p.polys.get(11)[0].getState_Polygon,
          p=>p.polys.get(11).push({...p.polys.get(11)[0],getState_PrimitiveId:()=>"other"})
        ]) {
          const p=probe();
          await p.call({marks:[first]});
          change(p);
          const count=p.writes.length;
          assert.ok((await p.call({op:"read",withMarks:true})).failure);
          assert.equal(p.writes.length,count);
        }
        """)

    def test_failed_creation_or_save_is_not_replayed(self):
        self.js(r"""
        for (const ids of [["border"],["a","a"],["a"],["a",""],["a",12]]) {
          const p=probe({ids});
          assert.match((await p.call({marks:[first,second]})).failure,/mark creation/);
          assert.equal(p.writes.includes("save"),false);
          assert.equal(p.writes.filter(v=>v[1]===3).length,ids[0]==="border"?1:2);
        }
        const p=probe({failSave:true});
        assert.match((await p.call({marks:[first]})).failure,/placement save/);
        assert.equal(p.writes.filter(v=>v==="save").length,1);
        """)
