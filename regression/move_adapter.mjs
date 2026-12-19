// Run the packaged move handler with a synthetic, single-page editor. No EDA session.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Script} from "node:vm";

const source = await readFile(new URL("../copperpact/sheet.js", import.meta.url), "utf8");
const script = new Script(`(async () => {\n${source}\n})()`, {filename: "sheet.js"});
const straight = {
  id: "part", ref: "U17", old: [300, 400], at: [305, 400],
  wires: [
    {id: "signal", old: [320, 410, 350, 410], line: [325, 410, 350, 410], net: "SENSE"},
    {id: "enable", old: [320, 400, 350, 400], line: [325, 400, 350, 400], net: "ENABLE"},
    {id: "flag", old: [320, 390, 350, 390], line: [325, 390, 350, 390], net: ""}
  ]
};
// One WIRE owns a T and a bend to a remote pin. Only the terminal at
// (320,410) moves. The other WIRE is a separate two-segment elbow.
const branched = {
  id: "part", ref: "U17", old: [300, 400], at: [305, 400],
  wires: [
    {id: "tree", net: "SENSE",
      old:  [350,410,375,410, 350,430,380,430, 320,410,350,410, 350,410,350,430],
      line: [350,410,375,410, 350,430,380,430, 325,410,350,410, 350,410,350,430]},
    {id: "bend", net: "ENABLE",
      old:  [355,380,355,400, 355,400,320,400],
      line: [355,380,355,400, 355,400,325,400]}
  ]
};
const labeled = {
  ...branched,
  attributes: {
    Designator: {id: "ref-text", offset: [-15,20], rotation: 0, align: "RIGHT_BOTTOM"},
    Name: {id: "name-text", offset: [10,-20], rotation: 90, align: "LEFT_BOTTOM"}
  }
};
// Both moved ends share the same T and a second direct connection. The
// stationary arm at y=430 must survive. The peer lists the segments reversed.
const shared = {
  ...labeled,
  wires: [
    {id:"tree", net:"SENSE", old:branched.wires[0].old,
      line:[350,410,370,410, 350,430,380,430, 325,410,350,410, 350,410,350,430]},
    {id:"pair", net:"ENABLE", old:[320,400,375,400], line:[325,400,370,400]}
  ]
};
const peer = {
  id:"peer", ref:"P39", old:[395,400], at:[390,400],
  wires: [
    {id:"pair", net:"ENABLE", old:[375,400,320,400], line:[370,400,325,400]},
    {id:"tree", net:"SENSE",
      old: [350,430,350,410, 350,410,320,410, 380,430,350,430, 375,410,350,410],
      line:[350,430,350,410, 350,410,325,410, 380,430,350,430, 370,410,350,410]}
  ]
};
// Independently specified native values after the component moves +5 in X.
const restored = {
  "ref-text": {x:290, y:420, rotation:0, alignMode:9},
  "name-text": {x:315, y:380, rotation:90, alignMode:3}
};
const ids = {U17: "part"};

function pairs(flat) {
  return Array.from({length: flat.length/4}, (_,i) => flat.slice(i*4,i*4+4));
}

// A native read can reorder segments and reverse each segment independently.
function readLine(segments, nested) {
  const rows = segments.map(([x,y,u,v],i) => i%2 ? [x,y,u,v] : [u,v,x,y]);
  rows.push(rows.shift());
  return nested ? rows : rows.flat();
}

async function trial(move, {fault, nested = false, follow = [], failure, written, savesExpected}) {
  let at = move.old, pending, saves = 0, persisted = 0;
  const batch = move === shared;
  let other = fault === "stale-peer" ? [395,405] : peer.old;
  const writes = [];
  const fields = [
    {key:"Name", id:"name-text", x:310, y:380, rotation:90, alignMode:3, visible:true},
    {key:"Designator", id:"ref-text", x:285, y:420, rotation:0, alignMode:9, visible:true}
  ];
  const [name, ref] = fields;
  if (fault === "stale-id") name.id = "replacement";
  if (fault === "stale-align") ref.alignMode = 3;
  const lines = new Map(move.wires.map(w => {
    const rows = pairs(w.old);
    if (fault === "stale-branch" && w.id === "tree") rows[1][2] += 5;
    return [w.id, {line: move === straight ? w.old : readLine(rows, nested), net: w.net}];
  }));
  if (fault === "stale") lines.get("enable").net = "EDITED";
  // Each write becomes observable only after the editor has synchronized.
  function queue(id, apply) {
    assert.equal(pending, undefined, "missing sync between writes");
    pending = apply;
    writes.push(id);
    return {};
  }
  const ready = () => true;
  const eda = {
    dmt_Project: {getCurrentProjectInfo: () => ({uuid: "test"})},
    dmt_Board: {getAllBoardsInfo: () => [{schematic: {page: [{uuid: "sheet"}]}}]},
    dmt_EditorControl: {openDocument: ready, waitForDocumentReady: ready, activateDocument: ready},
    sch_Document: {
      waitForAllDocsConsistent() {
        pending?.();
        pending = undefined;
        if (fault === "interrupted" && writes.at(-1) === "peer") return {ok:false,error:"sync interrupted"};
        return {ok: true};
      },
      save() { saves++; return fault !== "save"; }
    },
    sch_SourceDocument: {
      waitForPersistReady() {
        persisted++;
        return fault === "persist" ? {ok:false,error:"persistence failed"} : {ok:true};
      }
    },
    sch_PrimitiveComponent: {
      getAll() {
        const items = [{getState_PrimitiveId: () => "part", getState_Designator: () => "U17",
          getState_X: () => at[0], getState_Y: () => at[1]}];
        if (batch) items.push({getState_PrimitiveId: () => "peer", getState_Designator: () => "P39",
          getState_X: () => other[0], getState_Y: () => other[1]});
        return items;
      },
      modify(id, {x, y}) {
        if (batch && id === "peer") {
          if (fault === "peer-failed") return false;
          return queue(id, () => {
            if (fault === "peer-unmoved") return;
            other = [x,y];
            if (fault === "partial-pair") lines.get("pair").line = [325,400,375,400];
            if (fault === "dropped-wire") lines.delete("pair");
            if (fault === "missing-arm") lines.get("tree").line = [325,410,350,410,350,410,370,410];
            if (follow.includes("pair")) lines.get("pair").line = [325,400,370,400];
          });
        }
        assert.equal(id, "part");
        return queue(id, () => {
          at = [x, y];
          if (!move.attributes) return;
          // Library defaults replace the user's field positions and alignment.
          Object.assign(ref, {x:300, y:410, rotation:90, alignMode:3});
          Object.assign(name, {x:300, y:390, rotation:0, alignMode:9});
          if (fault === "reset-id") ref.id = "replacement";
          for (const lead of move.wires) {
            if (!follow.includes(lead.id)) continue;
            if (batch && lead.id === "pair") {
              // Each end follows its own component, so this is only final after P39 moves.
              lines.get("pair").line = [325,400,375,400];
              continue;
            }
            const rows = pairs(lead.line);
            // The pin followed, but the far end also shifted off the T.
            if (fault === "partial") rows[2][2] += 5;
            lines.set(lead.id, {line: readLine(rows, !nested),
              net: fault === "auto-net" ? "OTHER" : lead.net});
          }
        });
      }
    },
    sch_PrimitiveAttribute: {
      getAll(parent) {
        assert.equal(parent, "part");
        return fields.map(f => ({
          getState_PrimitiveId: () => f.id, getState_Key: () => f.key,
          getState_X: () => f.x, getState_Y: () => f.y, getState_Rotation: () => f.rotation,
          getState_AlignMode: () => f.alignMode, getState_ValueVisible: () => f.visible
        }));
      },
      modify(id, options) {
        assert.deepEqual({...options}, restored[id]);
        if (fault === "field-failed" && id === "name-text") return false;
        return queue(id, () => {
          Object.assign(fields.find(f => f.id === id), options);
          if (fault === "wrong-align" && id === "ref-text") ref.alignMode = 3;
          if (fault === "hidden" && id === "name-text") name.visible = false;
        });
      }
    },
    sch_PrimitiveWire: {
      getAll: () => Array.from(lines, ([id, w]) => ({getState_PrimitiveId: () => id,
        getState_Line: () => w.line, getState_Net: () => w.net})),
      modify(id, options) {
        if (batch) {
          assert.deepEqual(at, shared.at);
          assert.deepEqual(other, peer.at);
          assert.equal(name.x, 315);
          if (fault === "wire-failed" && id === "pair") return false;
        }
        if (id === "flag") assert.equal(Object.hasOwn(options, "net"), false, "flag must own its net");
        else assert.equal(options.net, lines.get(id).net);
        return queue(id, () => {
          if (fault === "unmoved" && id === "enable") return;
          const net = fault === "lost" && id === "signal" ? "" : options.net ?? "";
          const expected = move.wires.find(w => w.id === id).line;
          if (expected.length === 4) {
            assert.deepEqual([...options.line], expected);
            const [x, y, u, v] = options.line;
            lines.set(id, {line: [u, v, x, y], net});
            return;
          }
          // Exercise the API boundary: a single modify per primitive with
          // nested segment pairs, not one call per segment or a flat path.
          const rows = Array.from(options.line, row => Array.from(row));
          assert.deepEqual(rows, pairs(expected));
          if (id === "tree") {
            if (fault === "missing") rows.splice(1,1);
            if (fault === "extra") rows.push([380,430,380,445]);
            if (fault === "duplicate") rows[1] = rows[0];
            if (fault === "remote") rows[1][2] += 5;
          }
          if (id === "bend" && fault === "truncated") rows.splice(0,1);
          lines.set(id, {line: readLine(rows, !nested), net});
          if (fault === "late-change") lines.get("pair").line = [320,400,370,400];
          // A wire update undoes a field position after an apparently good restore.
          if (fault === "reverted" && id === "bend") name.x = 300;
        });
      }
    }
  };
  // The script receives its own request, separate from the comparison fixture.
  const receipt = batch ? {...ids, P39:"peer"} : ids;
  const args = structuredClone({action: "move", ids:receipt, moves:batch ? [move,peer] : [move]});
  if (batch) {
    const [,tree] = args.moves[1].wires;
    if (fault === "old-conflict") tree.old[8] += 5;
    if (fault === "target-conflict") tree.line[8] += 5;
    if (fault === "net-conflict") tree.net = "OTHER";
    if (fault === "missing-request") tree.line.splice(8,4);
    if (fault === "duplicate-part") args.moves.push(args.moves[0]);
  }
  const result = await script.runInNewContext({eda, __CLI__: {args}});
  const stale = fault?.startsWith("stale");
  if (!fault) assert.deepEqual({...result}, {ids:receipt, page: "sheet"});
  else assert.match(result.failure, failure ?? (stale ? /before lead/ : /after lead/), fault);
  const expected = written ?? (stale ? [] : [move.id, ...move.wires.map(w => w.id)]);
  assert.deepEqual(writes.sort(), [...expected].sort(), fault ?? "each required ID written once");
  assert.equal(pending, undefined);
  assert.deepEqual([saves, persisted], savesExpected ?? (fault ? [0, 0] : [1, 1]));
}

const singleCases = [null, "stale", "unmoved", "lost"];
const branchCases = [null, "stale-branch", "missing", "extra", "duplicate", "remote", "truncated"];
for (const fault of singleCases) await trial(straight, {fault});
for (const nested of [false,true]) {
  for (const fault of branchCases) await trial(branched, {fault, nested});
}
const fieldWrites = ["part", "ref-text", "name-text"];
const allWrites = [...fieldWrites, "tree", "bend"];
const fieldCases = [
  {written:allWrites},
  {follow:["tree"], written:[...fieldWrites, "bend"]},
  {follow:["tree","bend"], written:fieldWrites},
  {fault:"partial", follow:["tree"], failure:/wire changed while moving tree/, written:fieldWrites},
  {fault:"auto-net", follow:["tree"], failure:/wire ownership changed tree/, written:fieldWrites},
  {fault:"stale-id", failure:/attribute identity U17/, written:[]},
  {fault:"stale-align", failure:/before attribute U17/, written:[]},
  {fault:"reset-id", failure:/attribute identity U17/, written:["part"]},
  {fault:"reverted", failure:/after attribute U17/, written:allWrites},
  {fault:"wrong-align", failure:/after attribute U17/, written:fieldWrites},
  {fault:"hidden", failure:/after attribute U17/, written:fieldWrites}
];
for (const scenario of fieldCases) await trial(labeled, {...scenario, nested:true});
const both = [...fieldWrites, "peer"];
const firstWire = [...both, "tree"];
const complete = [...firstWire, "pair"];
const batchCases = [
  {written:complete},
  {follow:["pair"], written:firstWire},
  {follow:["tree","pair"], written:both},
  ...["old-conflict","target-conflict","net-conflict","missing-request"].map(fault =>
    ({fault, failure:/conflicting wire requests tree/, written:[]})),
  {fault:"duplicate-part", failure:/duplicate component U17/, written:[]},
  {fault:"stale-peer", failure:/before component P39/, written:[]},
  {fault:"field-failed", failure:/move attribute name-text/, written:["part","ref-text"]},
  {fault:"peer-failed", failure:/move P39/, written:fieldWrites},
  {fault:"peer-unmoved", failure:/after component P39/, written:both},
  {fault:"interrupted", failure:/sync interrupted/, written:both},
  {fault:"partial-pair", failure:/wire changed while moving pair/, written:both},
  {fault:"missing-arm", failure:/wire changed while moving tree/, written:both},
  {fault:"dropped-wire", failure:/missing or ambiguous primitive pair/, written:both},
  {fault:"late-change", failure:/wire changed while moving pair/, written:firstWire},
  {fault:"wire-failed", failure:/move lead pair/, written:firstWire},
  {fault:"save", failure:/save/, written:complete, savesExpected:[1,0]},
  {fault:"persist", failure:/persistence failed/, written:complete, savesExpected:[1,1]}
];
for (const scenario of batchCases) await trial(shared, scenario);
console.log(singleCases.length + 2*branchCases.length + fieldCases.length + batchCases.length,
  "offline move adapter checks passed");
