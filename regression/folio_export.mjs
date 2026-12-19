// Run the actual read-only bridge in a synthetic editor. No CLI session.
import { readFile } from "node:fs/promises";
import assert from "node:assert/strict";

const source = await readFile(new URL("../copperpact/folio.js", import.meta.url), "utf8");
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const bridge = new AsyncFunction("eda", "__CLI__", source);
const key = { action:"read", page:"p", i:0, name:"Page", schematic:"s" };
const ok = async () => true;
const widths = [];
const editor = {
  dmt_Project: { getCurrentProjectInfo: async () => ({ uuid:"slot" }) },
  dmt_Board: { getAllBoardsInfo: async () => [{ schematic:{uuid:"s", page:[{uuid:"p",name:key.name}]} }] },
  dmt_EditorControl: { openDocument:ok, waitForDocumentReady:ok, activateDocument:ok },
  dmt_Schematic: { getSchematicPageInfo: async () => ({showTitleBlock:false}) },
  sch_Document: { waitForAllDocsConsistent: async () => ({ok:true}) },
  sch_PrimitiveComponent: { getAll: async kind => kind==="sheet" ?
    [{getState_Symbol:()=>({name:"drawing"})}] : [] },
  sch_PrimitiveText: { getAll:async () => [] },
  sch_PrimitiveWire: { getAll:async () => [] },
  sch_ManufactureData: { getPngFile:async (_, {width}) => {
    widths.push(width);
    return { arrayBuffer:async () => new ArrayBuffer(width===2400 ? 6400000 : 17) };
  } }
};
const read = (width, enabled=true) => bridge(editor,
  {args:{...key,exportPages:enabled,previewWidth:width}});
assert.equal((await read(2400,false)).preview, "");
assert.match((await read(0)).failure, /preview width/);
const refusal = await read(2400);
assert.deepEqual(Object.keys(refusal).sort(), ["budget","encoded","oversize"]);
assert.equal(refusal.encoded, 8533336);
assert.ok(refusal.oversize && refusal.budget > 0 && refusal.budget < 8388608);
const row = await read(2000);
assert.equal(row.id, key.page);
assert.equal(row.preview, Buffer.alloc(17).toString("base64"));
assert.deepEqual(widths, [2400,2000]);
console.log("Native preview size guard and complete read response verified");
