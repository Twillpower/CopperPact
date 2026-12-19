// Run the packaged move handler with a synthetic, single-page editor. No EDA session.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Script} from "node:vm";

const source = await readFile(new URL("../copperpact/sheet.js", import.meta.url), "utf8");
const script = new Script(`(async () => {\n${source}\n})()`, {filename: "sheet.js"});
const move = {
  id: "part", ref: "U17", old: [300, 400], at: [305, 400],
  wires: [
    {id: "signal", old: [320, 410, 350, 410], line: [325, 410, 350, 410], net: "SENSE"},
    {id: "enable", old: [320, 400, 350, 400], line: [325, 400, 350, 400], net: "ENABLE"},
    {id: "flag", old: [320, 390, 350, 390], line: [325, 390, 350, 390], net: ""}
  ]
};
const ids = {U17: "part"};

async function trial(fault) {
  let at = move.old, pending, writes = 0, saves = 0, persisted = 0;
  const lines = new Map(move.wires.map(w => [w.id, {line: w.old, net: w.net}]));
  if (fault === "stale") lines.get("enable").net = "EDITED";
  // Each write becomes observable only after the editor has synchronized.
  function queue(apply) {
    assert.equal(pending, undefined, "missing sync between writes");
    pending = apply;
    writes++;
    return {};
  }
  const ready = () => true;
  const eda = {
    dmt_Project: {getCurrentProjectInfo: () => ({uuid: "test"})},
    dmt_Board: {getAllBoardsInfo: () => [{schematic: {page: [{uuid: "sheet"}]}}]},
    dmt_EditorControl: {openDocument: ready, waitForDocumentReady: ready, activateDocument: ready},
    sch_Document: {
      waitForAllDocsConsistent() { pending?.(); pending = undefined; return {ok: true}; },
      save() { saves++; return true; }
    },
    sch_SourceDocument: {waitForPersistReady() { persisted++; return {ok: true}; }},
    sch_PrimitiveComponent: {
      getAll: () => [{getState_PrimitiveId: () => "part", getState_Designator: () => "U17",
        getState_X: () => at[0], getState_Y: () => at[1]}],
      modify(id, {x, y}) {
        assert.equal(id, "part");
        return queue(() => { at = [x, y]; });
      }
    },
    sch_PrimitiveWire: {
      getAll: () => Array.from(lines, ([id, w]) => ({getState_PrimitiveId: () => id,
        getState_Line: () => w.line, getState_Net: () => w.net})),
      modify(id, options) {
        if (id === "flag") assert.equal(Object.hasOwn(options, "net"), false, "flag must own its net");
        else assert.equal(options.net, lines.get(id).net);
        return queue(() => {
          if (fault === "unmoved" && id === "enable") return;
          const [x, y, u, v] = options.line;
          const net = fault === "lost" && id === "signal" ? "" : options.net ?? "";
          lines.set(id, {line: [u, v, x, y], net});
        });
      }
    }
  };
  const result = await script.runInNewContext({eda, __CLI__: {args: {action: "move", ids, moves: [move]}}});
  assert.equal(writes, fault === "stale" ? 0 : 4);
  assert.equal(pending, undefined);
  assert.deepEqual([saves, persisted], fault ? [0, 0] : [1, 1]);
  if (!fault) assert.deepEqual({...result}, {ids, page: "sheet"});
  else assert.match(result.failure, fault === "stale" ? /before lead/ : /after lead/);
}

for (const fault of [null, "stale", "unmoved", "lost"]) await trial(fault);
console.log("4 offline move adapter checks passed");
