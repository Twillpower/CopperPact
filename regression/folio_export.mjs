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
const archive = Buffer.alloc(6800000,17);
archive.set([80,75,3,4]);
editor.sch_ManufactureData.getPngFile = async () => ({arrayBuffer:async()=>archive.buffer});
const first=await read(2400);
const part=Buffer.from(first.preview,"base64");
assert.deepEqual(first.segment,{offset:0,total:archive.length});
assert.ok(part.length>0 && part.length<archive.length && JSON.stringify(first).length<8388608);
const more=offset=>bridge(editor,{args:{...key,exportPages:true,previewWidth:2400,offset}});
const last=await more(part.length);
assert.deepEqual(last.segment,{offset:part.length,total:archive.length});
assert.deepEqual(Buffer.concat([part,Buffer.from(last.preview,"base64")]),archive);
assert.match((await more(-1)).failure,/preview offset/);
assert.match((await more(archive.length)).failure,/preview offset/);
console.log("Native preview size guard and complete read response verified");
