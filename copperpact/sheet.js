// Packaged code only. All user data travels through CLI JSON arguments.
const args = __CLI__.args;
function assert(test, message) {
  if (!test) throw Error(message);
}
function checked(result) {
  assert(result?.ok, JSON.stringify(result?.error ?? "source operation failed"));
  return result.value;
}
const projectId = (await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const boards = await eda.dmt_Board.getAllBoardsInfo();
assert(boards.length === 1 && boards[0].schematic?.page?.length === 1, "single sheet required");
const sch = boards[0].schematic, page = sch.page[0];
const key = {projectId, schematicName: sch.name, pageName: page.name};
async function activate() {
  const e = eda.dmt_EditorControl, tab = await e.openDocument(page.uuid);
  assert(tab && await e.waitForDocumentReady(tab) && await e.activateDocument(tab), "activate");
  await syncSheet();
}
async function syncSheet() {
  checked(await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}));
}
async function persist() {
  checked(await eda.sch_SourceDocument.waitForPersistReady({projectId}));
}
const cache = new Map();
function pads(geometry) {
  assert(geometry?.pads?.length, "missing footprint geometry");
  return geometry.pads.map(p => [p.padNumber, p.shape, p.type, p.plated, p.x, p.y,
    p.rotation, p.width, p.height, p.layerIds]).sort((a,b) => Number(a[0])-Number(b[0]));
}
async function library(code) {
  if (!cache.has(code)) {
    const d = await eda.lib_Device.getByLcscIds(code);
    assert(d?.symbol?.uuid && d?.footprint?.uuid, "missing " + code);
    const f = d.footprint;
    const geom = pads(await eda.lib_Footprint.getGeometry(f.uuid, f.libraryUuid));
    const meta = await eda.lib_Footprint.get(f.uuid, f.libraryUuid);
    const sym = await eda.lib_Symbol.getGeometry(d.symbol.uuid, d.symbol.libraryUuid);
    const roles = sym.pins.slice().sort((a,b)=>Number(a.pinNumber)-Number(b.pinNumber));
    assert(roles.length === geom.length && roles.every((p,i) =>
      p.pinNumber === String(i+1) && p.pinNumber === geom[i][0]), "pin map " + code);
    cache.set(code, {d, geom, name:meta.name, roles:roles.map(p=>p.pinName)});
  }
  return cache.get(code);
}
function equal(a,b) {return JSON.stringify(a) === JSON.stringify(b);}
async function create() {
  // Submit the asynchronous board rename before placing components.
  if (args.title) {
    assert(await eda.dmt_Board.modifyBoardName(boards[0].name,args.title.board),"board title");
  }
  for (const p of args.parts) {
    const {d,roles} = await library(p.code);
    assert(d.uuid === p.binding.device && d.name === p.binding.name &&
      d.footprint.uuid === p.binding.footprint && equal(roles,p.binding.roles), "changed " + p.code);
  }
  const ids = {}, pins = {};
  for (const p of args.parts) {
    const {d} = await library(p.code);
    const {primitiveId} = checked(await eda.sch_SourcePrimitiveComponent.add({
      ...key, designator:p.ref, name:d.name, libraryUuid:d.libraryUuid, x:p.at[0], y:p.at[1],
      rotation:p.rotation, mirror:p.mirror ?? false
    }));
    const geometry = checked(await eda.sch_SourcePin.getGeometry({...key,primitiveId}));
    assert(geometry.length === p.pins.length, "pin count " + p.ref);
    for (const [i,[x,y]] of (p.anchors ?? []).entries()) {
      checked(await eda.sch_SourcePrimitiveComponent.updateAttribute({
        ...key, primitiveId, key:i ? "Name" : "Designator", keyVisible:false, valueVisible:true, x, y, rotation:0
      }));
    }
    ids[p.ref] = primitiveId;
    pins[p.ref] = [];
    for (const pin of geometry) {
      const i = Number(pin.pinNumber)-1, net = p.pins[i];
      assert(pin.pinName === p.binding.roles[i], "pin role " + p.ref);
      pins[p.ref][i] = [pin.x,pin.y,pin.side];
      if (net === null) {
        checked(await eda.sch_SourcePin.setNoConnect({...key,primitiveId,pinId:pin.pinId,noConnect:true}));
      }
    }
  }
  await persist();
  return {ids,pins};
}
async function visibleFields(id) {
  const attrs = await eda.sch_PrimitiveAttribute.getAll(id);
  return ["Designator","Name"].map(key => {
    const found = attrs.filter(a=>a.getState_Key()===key);
    assert(found.length===1, "missing or ambiguous attribute "+key);
    return found[0];
  });
}
async function connect() {
  for (const {line,net,label,flag,branches=[]} of args.routes) {
    checked(await eda.sch_SourcePrimitiveWire.add({...key,line:[line,...branches],...(flag||label ? {} : {net})}));
    if (flag) {
      checked(await eda.sch_SourcePrimitiveComponent.addNetFlag({...key,
        type:flag,net,x:line.at(-2),y:line.at(-1)}));
    } else if (label) {
      checked(await eda.sch_SourcePrimitiveAttribute.addNetLabel({...key,
        net,x:label[0],y:label[1],rotation:label[2]}));
    }
  }
  await persist();
  await activate();
  for (const [ref,x] of Object.entries(args.rightEdges ?? {})) {
    const fields = await visibleFields(args.ids[ref]);
    for (const attr of fields) {
      // ESCH_PrimitiveTextAlignMode.RIGHT_BOTTOM preserves a fixed right
      // edge for dynamically evaluated component values.
      await eda.sch_PrimitiveAttribute.modify(attr.getState_PrimitiveId(), {x,alignMode:9});
    }
    await syncSheet();
  }
  for (const frame of args.frames) {
    const [x,y,w,h] = frame.box;
    await eda.sch_PrimitiveRectangle.create(x,y,w,h,0,0,"#629883","none",1);
    await eda.sch_PrimitiveText.create(x+12,y-17,frame.title,0,"#174A41",null,13,true);
  }
  await eda.sch_PrimitiveText.create(35,790,args.name,0,"#154662",null,16,true);
  await eda.sch_PrimitiveText.create(945,790,"原理图审查  /  禁止上电",0,"#993621",null,11,true);
  for (const panel of args.panels ?? []) {
    const [x,y,w,h] = panel.box;
    await eda.sch_PrimitiveRectangle.create(x,y,w,h,0,0,"#98ADBC","none",1);
    for (const [a,b,value,heading] of panel.texts) {
      await eda.sch_PrimitiveText.create(a,b,value,0,heading ? "#154662" : "#263841",
                                         null,heading ? 13 : 11,heading);
    }
  }
  if (args.index?.length) {
    const text = (x,y,s,color,size,bold=false) =>
      eda.sch_PrimitiveText.create(x,y,s,0,color,null,size,bold);
    await text(40,153,"跨区信号", "#174A41",13,true);
    await text(165,153,"分区    位号.脚号", "#174A41",12,true);
    for (const [i,[net,refs]] of args.index.entries()) {
      const y=130-16*i;
      await text(40,y,net,"#154662",10);
      await text(165,y,refs,"#263841",10);
    }
  }
  return args.ids;
}
function sameSegment(actual, line) {
  return line.length === 4 && (equal(actual,line) || equal(actual,[...line.slice(2),...line.slice(0,2)]));
}
function checkMoves(components, wires, state) {
  for (const move of args.moves) {
    const c = components.find(p=>p.getState_PrimitiveId()===move.id);
    assert(c && c.getState_Designator()===move.ref &&
      equal([c.getState_X(),c.getState_Y()],state === "before" ? move.old : move.at),
      state+" component "+move.ref);
    for (const lead of move.wires) {
      const w = wires.find(w=>w.getState_PrimitiveId()===lead.id);
      const line = state === "before" ? lead.old : lead.line;
      assert(w && sameSegment(w.getState_Line(),line) && w.getState_Net()===lead.net,
        state+" lead "+move.ref+" "+lead.id+" "+JSON.stringify([w?.getState_Line(),w?.getState_Net()]));
    }
  }
}
async function revise() {
  await activate();
  const components = eda.sch_PrimitiveComponent, wires = eda.sch_PrimitiveWire;
  checkMoves(await components.getAll(), await wires.getAll(), "before");
  for (const move of args.moves) {
    const [x,y] = move.at;
    assert(await components.modify(move.id,{x,y}), "move "+move.ref);
    await syncSheet();
    for (const lead of move.wires) {
      // Omitting a named net asks the editor to infer it at the new tip.
      // A power flag owns its net independently and needs no new label.
      const options = {line:lead.line};
      if (lead.net) options.net = lead.net;
      assert(await wires.modify(lead.id,options), "move lead "+lead.id);
      await syncSheet();
    }
  }
  checkMoves(await components.getAll(), await wires.getAll(), "after");
  return args.ids;
}
async function read() {
  await activate();
  const file = await eda.sch_ManufactureData.getNetlistFile("circuit.enet","JLCEDA");
  const rows = Object.values(JSON.parse(await file.text()).components);
  const comps = await eda.sch_PrimitiveComponent.getAll();
  const wires = (await eda.sch_PrimitiveWire.getAll()).map(w=>({
    id:w.getState_PrimitiveId(),line:w.getState_Line(),net:w.getState_Net()
  }));
  const parts = [];
  for (const row of rows) {
    const prop = row.props, ref = prop.Designator, code = prop["Supplier Part"];
    const matches = comps.filter(c=>c.getState_Designator()===ref);
    assert(matches.length === 1, "identity " + ref);
    const c = matches[0], fp = c.getState_Footprint();
    const lib = await library(code);
    const actual = pads(await eda.lib_Footprint.getGeometry(fp.uuid,"project"));
    const valid = fp.uuid === prop.Footprint && fp.name === lib.name && equal(actual,lib.geom);
    const pins = JSON.parse(JSON.stringify(await c.getAllPins())).sort((a,b)=>Number(a.pinNumber)-Number(b.pinNumber));
    const entries = pins.map((p,i)=>{
      const n = String(i+1), item = row.pinInfoMap[n];
      assert(n === p.pinNumber && item?.number === n && item.props["Pin Number"] === n &&
        item.name === p.pinName && typeof p.noConnected === "boolean", "pin evidence "+ref+"."+n);
      return item;
    });
    assert(entries.length === Object.keys(row.pinInfoMap).length, "missing pins "+ref);
    if (args.rightAligned?.includes(ref)) {
      const fields = await visibleFields(c.getState_PrimitiveId());
      assert(fields.every(a=>a.getState_AlignMode()===9 && a.getState_ValueVisible()),
             "attribute alignment "+ref);
    }
    parts.push({ref,code,uid:prop["Unique ID"],primitive:c.getState_PrimitiveId(),
      at:[c.getState_X(),c.getState_Y()],rotation:c.getState_Rotation(),
      ...(args.orientation ? {mirror:c.getState_Mirror()} : {}),
      pins:entries.map(p=>p.net || null),roles:entries.map(p=>p.name),nc:pins.map(p=>p.noConnected),
      points:pins.map(p=>[p.x,p.y]),footprint:valid ? lib.d.footprint.uuid : null,
      local_footprint:fp.uuid,package:fp.name,pads:actual.map(p=>p[0]),geometry:actual});
  }
  assert(comps.filter(c=>c.getState_Designator()).length === parts.length, "extra parts");
  const rules = await eda.sch_Drc.check(true,false,true);
  assert(Array.isArray(rules), "DRC unavailable");
  const drc = rules.map(r=>[r.type,r.rule,(r.primitives??[]).map(p=>p.name)]);
  const notes = (await eda.sch_PrimitiveText.getAll()).map(t=>[t.getState_X(),t.getState_Y(),t.getState_Content()]);
  const png = await eda.sch_ManufactureData.getPngFile("circuit.png",{width:2000});
  const data = new Uint8Array(await png.arrayBuffer());
  let binary = "";
  for (let i=0;i<data.length;i+=8192) binary+=String.fromCharCode(...data.subarray(i,i+8192));
  const frames = (await eda.sch_PrimitiveRectangle.getAll()).map(r=>
    [r.getState_TopLeftX(),r.getState_TopLeftY(),r.getState_Width(),r.getState_Height()]);
  return {parts,wires,notes,frames,drc,pages:sch.page.length,page:page.uuid,preview:btoa(binary),
          ...(args.titles ? {titles:{sheet:sch.name,board:boards[0].name}} : {})};
}
try {
  if (args.action === "read") return await read();
  if (args.action === "place") return await create();
  assert(["connect","move"].includes(args.action),"unknown action");
  const ids = args.action === "connect" ? await connect() : await revise();
  assert(await eda.sch_Document.save(),"save");
  await persist();
  if (args.action === "connect" && args.title) {
    assert(await eda.dmt_Schematic.modifySchematicName(sch.uuid,args.title.sheet),"schematic title");
    await syncSheet();
    await persist();
  }
  return {ids,page:page.uuid};
} catch (error) {
  return {failure:String(error).slice(0,300)};
}
