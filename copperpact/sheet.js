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
  if (args.append) return args.ids;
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
function segments(line) {
  assert(Array.isArray(line) && line.length, "missing wire segments");
  if (Array.isArray(line[0])) {
    assert(line.every(row=>Array.isArray(row) && row.length===4), "unknown wire format");
    line = line.flat();
  }
  assert(line.length%4===0 && line.every(Number.isFinite), "invalid wire segments");
  return Array.from({length:line.length/4},(_,i)=>line.slice(i*4,i*4+4));
}
function sameSegment(actual, line) {
  const keys = value => segments(value).map(([x,y,a,b]) =>
    JSON.stringify(x<a || (x===a && y<b) ? [x,y,a,b] : [a,b,x,y])).sort();
  return equal(keys(actual),keys(line));
}
function point(p) {
  return Array.isArray(p) && p.length===2 && p.every(Number.isFinite);
}
function checkLabelShift(move, lead) {
  const {label} = lead;
  const dx = move.at[0]-move.old[0], dy = move.at[1]-move.old[1];
  const old = segments(lead.old), [x,y,u,v] = old[0];
  assert(lead.net && label && typeof label.id==="string" && label.id &&
    point(label.old) && point(label.at) && old.length===1 && (dx || dy) &&
    sameSegment(lead.line,[x+dx,y+dy,u+dx,v+dy]), "invalid label translation "+lead.id);
  const [a,b] = label.old;
  assert((a-x)*(a-u)<=0 && (b-y)*(b-v)<=0 && equal(label.at,[a+dx,b+dy]),
    "label must follow both endpoints "+lead.id);
}
function batchWires() {
  const parts = new Set(), groups = new Map(), labels = new Map();
  assert(Array.isArray(args.moves) && args.moves.length, "missing moves");
  for (const move of args.moves) {
    assert(move.id && args.ids[move.ref]===move.id && !parts.has(move.id) &&
      point(move.old) && point(move.at),
      "invalid or duplicate component "+move.ref);
    parts.add(move.id);
    assert(Array.isArray(move.wires), "missing wire list "+move.ref);
    for (const lead of move.wires) {
      assert(typeof lead.id==="string" && lead.id && typeof lead.net==="string", "missing wire identity or name");
      const prior = groups.get(lead.id);
      if (lead.label!==undefined) {
        checkLabelShift(move,lead);
        const id = lead.label.id;
        // Require two distinct participants and a single owner for each attribute.
        if (!prior) {
          assert(!labels.has(id), "duplicate label "+id);
          labels.set(id,move.id);
        } else {
          assert(labels.get(id) && labels.get(id)!==move.id, "conflicting label "+id);
          labels.set(id,null);
        }
      }
      if (prior) {
        // Both terminals must describe the same complete initial and final WIRE.
        assert(prior.net===lead.net && sameSegment(prior.old,lead.old) &&
          sameSegment(prior.line,lead.line) && prior.label?.id===lead.label?.id &&
          equal(prior.label?.old,lead.label?.old) && equal(prior.label?.at,lead.label?.at),
          "conflicting wire requests "+lead.id);
      } else {
        for (const line of [lead.old,lead.line]) {
          assert(segments(line).every(([x,y,u,v])=>(x===u)!==(y===v)), "invalid lead "+lead.id);
        }
        groups.set(lead.id,lead);
      }
    }
  }
  assert([...labels.values()].every(first=>first===null), "missing second label request");
  return [...groups.values()];
}
function primitive(items, id) {
  const matches = items.filter(p=>p.getState_PrimitiveId()===id);
  assert(matches.length===1, "missing or ambiguous primitive "+id);
  return matches[0];
}
async function checkParts(components, state) {
  for (const move of args.moves) {
    const c = primitive(components,move.id);
    assert(c.getState_Designator()===move.ref &&
      equal([c.getState_X(),c.getState_Y()],state === "before" ? move.old : move.at),
      state+" component "+move.ref);
    await moveFields(move,state);
  }
}
function checkWires(wires, groups, state) {
  for (const lead of groups) {
    const w = primitive(wires,lead.id);
    const line = state === "before" ? lead.old : lead.line;
    assert(sameSegment(w.getState_Line(),line) && w.getState_Net()===lead.net,
      state+" lead "+lead.id+" "+JSON.stringify([w.getState_Line(),w.getState_Net()]));
  }
}
function needsWireUpdate(wires, lead) {
  const active = primitive(wires,lead.id);
  assert(active.getState_Net()===lead.net, "wire ownership changed "+lead.id);
  const line = active.getState_Line();
  if (sameSegment(line,lead.line)) return false;
  assert(sameSegment(line,lead.old), "wire changed while moving "+lead.id);
  return true;
}
async function netLabel(lead, phase, original) {
  const {label} = lead;
  // 4.1 exposes the persisted NET child as Name on the wire. Match the
  // saved ID, not a name lookup alone, and reject ambiguous children.
  const fields = (await eda.sch_PrimitiveAttribute.getAll(lead.id))
    .filter(f=>["NET","Name"].includes(f.getState_Key()));
  const f = fields[0];
  assert(fields.length===1 && f.getState_PrimitiveId()===label.id &&
    f.getState_ParentPrimitiveId()===lead.id && f.getState_Value()===lead.net &&
    f.getState_ValueVisible()===true, "label identity "+lead.id);
  const style = [f.getState_Key(),f.getState_Rotation(),f.getState_AlignMode(),f.getState_KeyVisible()];
  assert(!original || equal(style,original), "label format changed "+label.id);
  const at = [f.getState_X(),f.getState_Y()];
  if (phase==="restore" && equal(at,label.old)) {
    // Keep the original NET child. Do not recreate it or rewrite its value.
    const [x,y] = label.at;
    const result = await eda.sch_PrimitiveAttribute.modify(label.id,{x,y});
    assert(result!==false, "move label "+label.id);
    await syncSheet();
  } else {
    assert(equal(at,phase==="before" ? label.old : label.at), phase+" label position "+label.id);
  }
  return style;
}
async function moveFields(move, phase) {
  if (!move.attributes) return;
  const fields = await visibleFields(move.id);
  for (const field of fields) {
    const attr = move.attributes[field.getState_Key()];
    assert(attr && attr.id===field.getState_PrimitiveId(), "attribute identity "+move.ref);
    const [u,v] = phase==="before" ? move.old : move.at;
    const x=u+attr.offset[0], y=v+attr.offset[1];
    const alignMode = {LEFT_BOTTOM:3, RIGHT_BOTTOM:9}[attr.align];
    if (phase==="restore") {
      // Moving a component resets its labels to library defaults.
      const options = {x,y,rotation:attr.rotation};
      if (alignMode) options.alignMode=alignMode;
      const result = await eda.sch_PrimitiveAttribute.modify(attr.id,options);
      assert(result!==false, "move attribute "+attr.id);
      await syncSheet();
    } else {
      assert(field.getState_ValueVisible() && field.getState_X()===x && field.getState_Y()===y &&
             (!alignMode || field.getState_AlignMode()===alignMode), phase+" attribute "+move.ref);
    }
  }
}
async function revise() {
  const groups = batchWires();
  const labeled = groups.filter(lead=>lead.label), styles = new Map();
  await activate();
  const components = eda.sch_PrimitiveComponent, wires = eda.sch_PrimitiveWire;
  await checkParts(await components.getAll(),"before");
  checkWires(await wires.getAll(),groups,"before");
  for (const lead of labeled) styles.set(lead.id,await netLabel(lead,"before"));
  for (const move of args.moves) {
    const [x,y] = move.at;
    assert(await components.modify(move.id,{x,y}), "move "+move.ref);
    await syncSheet();
    await moveFields(move,"restore");
  }
  // Only after all pins and fields have moved can a shared wire be final.
  // Reject a partial auto-update anywhere in the batch before touching any wire.
  await checkParts(await components.getAll(),"after");
  const active = await wires.getAll();
  const pending = new Set(groups.filter(lead=>needsWireUpdate(active,lead)));
  for (const lead of groups) {
    // Earlier writes may have changed the editor's live state.
    if (pending.has(lead) && needsWireUpdate(await wires.getAll(),lead)) {
      if (lead.label) await netLabel(lead,"before",styles.get(lead.id));
      const rows = segments(lead.line);
      const options = {line:rows.length===1 ? rows[0] : rows};
      if (lead.net) options.net = lead.net; // A power flag owns its net independently.
      assert(await wires.modify(lead.id,options), "move lead "+lead.id);
      await syncSheet();
    }
    if (lead.label) {
      checkWires(await wires.getAll(),[lead],"after");
      await netLabel(lead,"restore",styles.get(lead.id));
    }
  }
  await checkParts(await components.getAll(),"after");
  checkWires(await wires.getAll(),groups,"after");
  for (const lead of labeled) await netLabel(lead,"after",styles.get(lead.id));
  return args.ids;
}
async function prune() {
  await activate();
  const ids = {...args.ids};
  for (const id of args.wires) {
    assert(await eda.sch_PrimitiveWire.delete(id), "remove wire "+id);
  }
  for (const ref of args.remove) {
    assert(ids[ref] && await eda.sch_PrimitiveComponent.delete(ids[ref]), "remove part "+ref);
    delete ids[ref];
  }
  await syncSheet();
  return ids;
}
async function refeed() {
  const {fields,before,after,ids} = args;
  assert(before !== after && [before,after].every(n=>["VHI","VIN"].includes(n)) &&
    ((fields.length === 1 && fields[0].key === "NET") || (fields.length >= 3 && fields.length <= 6)) &&
    new Set(fields.map(x=>x.id)).size === fields.length,
    "rail scope");
  await activate();
  async function current({owner,id,key}) {
    const attrs = await eda.sch_PrimitiveAttribute.getAll(owner);
    const found = attrs.filter(a=>a.getState_PrimitiveId()===id);
    assert(found.length===1 && found[0].getState_ParentPrimitiveId()===owner &&
      (found[0].getState_Key()===key || (key==="NET" && found[0].getState_Key()==="Name")),
      "rail identity "+key);
    return found[0].getState_Value();
  }
  for (const f of fields) assert(await current(f)===before, "rail changed "+f.key);
  for (const f of fields) {
    // The host can mirror a flag's global net into its visible name.
    const value = await current(f);
    if (value===after) continue;
    assert(value===before, "unexpected rail "+f.key);
    const result = f.key==="NET" ?
      await eda.sch_PrimitiveWire.modify(f.owner,{net:after}) :
      await eda.sch_PrimitiveAttribute.modify(f.id,{value:after});
    assert(result, "rail update "+f.key);
    await syncSheet();
  }
  for (const f of fields) assert(await current(f)===after,"rail result "+f.key);
  return ids;
}
async function replacePart() {
  const {part, before, ids} = args;
  const oldId = ids[part.ref], lib = await library(part.code), d = lib.d;
  assert(oldId && before !== part.code && d.uuid === part.binding.device &&
    d.name === part.binding.name && d.footprint.uuid === part.binding.footprint &&
    equal(lib.roles,part.binding.roles), "replacement binding");
  const geometry = id => eda.sch_SourcePin.getGeometry({...key, primitiveId:id});
  const points = pins => pins.map(p=>[p.pinNumber,p.pinName,p.x,p.y,p.side]).sort();
  const initial = points(checked(await geometry(oldId)));
  assert(initial.length === 2, "two-terminal replacement required");
  const {primitiveId} = checked(await eda.sch_SourcePrimitiveComponent.replace({
    ...key, primitiveId:oldId, name:d.name, libraryUuid:d.libraryUuid
  }));
  assert(primitiveId && equal(initial,points(checked(await geometry(primitiveId)))), "replacement pin shift");
  for (const [i,[x,y]] of part.anchors.entries()) {
    checked(await eda.sch_SourcePrimitiveComponent.updateAttribute({
      ...key, primitiveId, key:i ? "Name" : "Designator", keyVisible:false, valueVisible:true,
      x,y, rotation:0
    }));
  }
  await persist();
  await activate();
  return {...ids,[part.ref]:primitiveId};
}
async function read() {
  await activate();
  const file = await eda.sch_ManufactureData.getNetlistFile("circuit.enet","JLCEDA");
  const rows = Object.values(JSON.parse(await file.text()).components);
  const comps = await eda.sch_PrimitiveComponent.getAll();
  const wires = (await eda.sch_PrimitiveWire.getAll()).map(w=>({
    id:w.getState_PrimitiveId(),line:segments(w.getState_Line()).flat(),net:w.getState_Net()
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
async function canvas() {
  await syncSheet();
  const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
  assert(doc?.uuid === page.uuid, "当前图页已切换");
  const raw = await eda.sys_FileManager.getDocumentSource();
  assert(typeof raw === "string" && raw.includes("\n"), "图页源码不可用");
  const first = raw.slice(0,raw.indexOf("\n")).trimEnd();
  assert(first.startsWith('{"type":"DOCHEAD"}||') && first.endsWith("|"), "图页头格式未知");
  const header = JSON.parse(first.slice(first.indexOf("||")+2,-1));
  assert(header.uuid === page.uuid && header.docType === "SCH_PAGE","图页身份变化");
  // The editor generates a new client and timestamps on every export.
  delete header.client;
  delete header.updateTime;
  delete header.version;
  const source = JSON.stringify(header)+raw.slice(raw.indexOf("\n"));
  // Detect unsaved changes inside this editor. The engine also compares
  // the complete persisted files before authorizing the next operation.
  let code = 2166136261;
  for (let i=0;i<source.length;i++) code=Math.imul(code^source.charCodeAt(i),16777619);
  return [page.uuid,doc.tabId,source.length,code];
}
async function focus() {
  if (args.board && boards[0].name !== args.board) {
    assert(await eda.dmt_Board.modifyBoardName(boards[0].name,args.board),"board title");
    assert(await eda.dmt_Project.waitForReady(),"board not ready");
  }
  await activate();
  const stamp = await canvas();
  if (args.region) {
    assert(await eda.dmt_EditorControl.zoomToRegion(...args.region,stamp[1]),"zoom");
  }
  return {page:page.uuid,stamp};
}
try {
  if (args.action === "focus") return await focus();
  if (args.live) {
    assert(equal(await canvas(),args.live),"画布已变化，停止自动操作");
    if (args.action === "check") return {page:page.uuid};
    if (args.action === "place") {
      const result = await create();
      await syncSheet();
      assert(await eda.sch_Document.save(),"save");
      await persist();
      return {...result,page:page.uuid,stamp:await canvas()};
    }
  }
  if (args.action === "read") return await read();
  if (args.action === "place") return await create();
  assert(["connect","move","replace","refeed","prune"].includes(args.action),"unknown action");
  const ids = args.action === "connect" ? await connect() :
    args.action === "prune" ? await prune() :
    args.action === "refeed" ? await refeed() :
    args.action === "replace" ? await replacePart() : await revise();
  assert(await eda.sch_Document.save(),"save");
  await persist();
  if (args.action === "connect" && args.title) {
    assert(await eda.dmt_Schematic.modifySchematicName(sch.uuid,args.title.sheet),"schematic title");
    if (args.live) assert(await eda.dmt_Project.waitForReady(),"sheet not ready");
    await syncSheet();
    await persist();
  }
  return {ids,page:page.uuid,...(args.live ? {stamp:await canvas()} : {})};
} catch (error) {
  return {failure:String(error).slice(0,300)};
}
