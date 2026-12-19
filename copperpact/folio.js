// This adapter only operates on an exclusive, newly initialized project.
const a=__CLI__.args;
function check(v,why) { if (!v) throw Error(why); }
function ok(r) { check(r?.ok,JSON.stringify(r?.error ?? "source operation failed")); return r.value; }
const tree=eda.dmt_Schematic, editor=eda.dmt_EditorControl;
const q=(await eda.dmt_Project.getCurrentProjectInfo()).uuid;
const boards=await eda.dmt_Board.getAllBoardsInfo();
check(boards.length===1 && boards[0].schematic, "board");
const sch=boards[0].schematic;
const ready=async()=>check(await eda.dmt_Project.waitForReady(q,60000),"project tree");
const sync=async()=>ok(await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}));
const persist=async()=>ok(await eda.sch_SourceDocument.waitForPersistReady({projectId:q}));
async function activate(page) {
  const tab=await editor.openDocument(page.uuid);
  check(tab && await editor.waitForDocumentReady(tab) && await editor.activateDocument(tab),"activate "+page.name);
  await sync();
}
async function setup() {
  check(sch.page.length===1,"not an empty project");
  const ids=[sch.page[0].uuid];
  for (const [i,name] of a.names.entries()) {
    if (i) {
      ids.push(await tree.createSchematicPage(sch.uuid));
      await ready();
    }
    const original=await tree.getSchematicPageInfo(ids[i]);
    if (original.name!==name) {
      check(await tree.modifySchematicPageName(ids[i],name),"rename "+name);
      await ready();
    }
  }
  await persist();
  const actual=(await tree.getSchematicInfo(sch.uuid)).page;
  check(actual.length===ids.length && actual.every((p,i)=>p.uuid===ids[i] && p.name===a.names[i]),"page order");
  return {ids,schematic:sch.uuid};
}
function atPage() {
  const p=sch.page[a.i];
  check(p && p.uuid===a.page && p.name===a.name && sch.uuid===a.schematic,"wrong page");
  return p;
}
async function populate() {
  const page=atPage();
  const key={projectId:q,schematicName:sch.name,pageName:page.name};
  const source=eda.sch_SourcePrimitiveComponent;
  const ids={}, devices=new Map();
  for (const p of a.parts) {
    if (!devices.has(p.code)) {
      const d=await eda.lib_Device.getByLcscIds(p.code);
      const [device,symbol,footprint,name]=a.bindings[p.code];
      check(d?.uuid===device && d.name===name && d.symbol?.uuid===symbol &&
        d.footprint?.uuid===footprint,"library changed "+p.code);
      devices.set(p.code,d);
    }
    const d=devices.get(p.code);
    const {primitiveId:id,designator}=ok(await source.add({...key,designator:p.ref,name:d.name,
      libraryUuid:d.libraryUuid,x:p.at[0],y:p.at[1],rotation:0,mirror:false,
      ...(p.native?{subPartName:p.native}:{})}));
    check(id && designator===p.ref,"unexpected designator "+p.unit+" "+designator);
    ids[p.unit]=id;
    const geometry=ok(await eda.sch_SourcePin.getGeometry({...key,primitiveId:id}));
    // SourcePin may enumerate all physical pins, whereas the canvas exposes
    // only this unit. Accept exactly one of the two evidenced sets.
    const numbers=geometry.map(t=>t.pinNumber).sort().join(",");
    check(numbers===p.pins.map(t=>t[0]).sort().join(",") ||
      (p.native && numbers===p.physicalPins),"pin count "+p.unit);
    if(p.native) {
      const actual=ok(await source.get({...key,primitiveId:id}));
      check(actual.subPartName===p.native,"unexpected library unit "+p.unit);
    }
    for (const [n,name,x,y,nc] of p.pins) {
      const pin=geometry.find(t=>t.pinNumber===n);
      check(pin && (pin.pinName||"")===(name||"") && pin.x===x && pin.y===y,
            "geometry "+p.unit+"."+n+" "+JSON.stringify([x,y,pin?.x,pin?.y]));
      if (nc) ok(await eda.sch_SourcePin.setNoConnect({...key,primitiveId:id,pinId:pin.pinId,noConnect:true}));
    }
    for (const [i,attr] of ["Designator","Name"].entries()) {
      ok(await source.updateAttribute({...key,primitiveId:id,key:attr,keyVisible:false,valueVisible:true,
        x:p.anchor[0],y:p.anchor[1]-i*12,rotation:0}));
    }
  }
  await persist();
  return {ids};
}
async function connect() {
  const page=atPage();
  const key={projectId:q,schematicName:sch.name,pageName:page.name};
  for (const [net,line,label] of a.lines) {
    ok(await eda.sch_SourcePrimitiveWire.add({...key,line}));
    if(label) ok(await eda.sch_SourcePrimitiveAttribute.addNetLabel({...key,net,x:label[0],y:label[1],rotation:label[2]}));
  }
  await persist();
  await activate(page);
  const local=await eda.sch_PrimitiveComponent.getAll("part",false);
  const physical={...a.physical};
  for (const [unit,id] of Object.entries(a.ids)) {
    const c=local.find(c=>c.getState_PrimitiveId()===id);
    const ref=unit.split(".")[0];
    check(c && c.getState_Designator()===ref,"missing "+unit);
    const uid=c.getState_UniqueId();
    check(uid,"missing physical identity "+unit);
    if (physical[ref] && physical[ref]!==uid) {
      check(unit.includes("."),"duplicate "+unit);
      check(await eda.sch_PrimitiveComponent.modify(id,{uniqueId:physical[ref]}),"physical identity "+unit);
      await sync();
      // Reassigning physical identity resets both caption offsets to symbol defaults.
      const [x,y]=a.anchors[unit];
      const fields=await eda.sch_PrimitiveAttribute.getAll(id);
      for (const [i,k] of ["Designator","Name"].entries()) {
        const attrs=fields.filter(t=>t.getState_Key()===k);
        check(attrs.length===1,"unexpected caption "+unit);
        const result=await eda.sch_PrimitiveAttribute.modify(attrs[0].getState_PrimitiveId(),
          {x,y:y-12*i,rotation:0});
        check(result!==false,"restore caption "+unit);
        await sync();
      }
    } else physical[ref]=uid;
  }
  check(await tree.modifySchematicPageTitleBlock(false,{}),"title block");
  await ready();
  for (const [x,y,w,h] of a.frames)
    await eda.sch_PrimitiveRectangle.create(x,y,w,h,0,0,"#639889","none",1);
  for (const [x,y,text,size,color] of a.texts)
    await eda.sch_PrimitiveText.create(x,y,text,0,color,null,size,size>11);
  check(await eda.sch_Document.save(),"save");
  await sync();
  await persist();
  return {physical};
}
function pads(geom) {
  return geom.pads.map(p=>[p.padNumber,p.shape,p.type,p.plated,p.x,p.y,p.rotation,p.width,p.height,p.layerIds])
    .sort((a,b)=>a[0].localeCompare(b[0]));
}
async function readPage() {
  const page=atPage();
  await activate(page);
  const comps=await eda.sch_PrimitiveComponent.getAll("part",false);
  const items=[],verified=new Map();
  for (const c of comps) {
    const id=c.getState_PrimitiveId(),fp=c.getState_Footprint();
    const code=a.codes[id];
    check(code,"unexpected component "+id);
    if (!verified.has(code)) {
      const d=await eda.lib_Device.getByLcscIds(code);
      const lib=pads(await eda.lib_Footprint.getGeometry(d.footprint.uuid,d.footprint.libraryUuid));
      verified.set(code,JSON.stringify(lib));
    }
    check(verified.get(code)===JSON.stringify(pads(await eda.lib_Footprint.getGeometry(fp.uuid,"project"))),
      "pad geometry "+code);
    const attr=await eda.sch_PrimitiveAttribute.getAll(id);
    const fields=attr.filter(t=>["Designator","Name"].includes(t.getState_Key())).map(t=>
      [t.getState_Key(),t.getState_ValueVisible(),t.getState_X(),t.getState_Y(),t.getState_Value()]);
    const pins=JSON.parse(JSON.stringify(await c.getAllPins())).map(p=>[p.pinNumber,p.pinName,p.x,p.y,p.noConnected]);
    items.push({id,ref:c.getState_Designator(),native:c.getState_SubPartName(),uid:c.getState_UniqueId(),
      at:[c.getState_X(),c.getState_Y()],footprint:fp.uuid,pins,fields});
  }
  const wires=(await eda.sch_PrimitiveWire.getAll()).flatMap(w=>{
    const raw=w.getState_Line();
    check(Array.isArray(raw) && raw.length && (!Array.isArray(raw[0]) ||
      raw.every(s=>Array.isArray(s) && s.length===4)),"wire shape");
    const line=raw.flat();
    check(line.length%4===0 && line.every(Number.isFinite),"wire coordinates");
    return Array.from({length:line.length/4},(_,i)=>[w.getState_Net(),line.slice(4*i,4*i+4)]);
  });
  const texts=(await eda.sch_PrimitiveText.getAll()).map(t=>[t.getState_X(),t.getState_Y(),t.getState_Content()]);
  const sheets=await eda.sch_PrimitiveComponent.getAll("sheet",false);
  check(sheets.length===1,"paper count");
  const row={items,wires,texts,preview:"",name:page.name,id:page.uuid,paper:sheets[0].getState_Symbol().name,
    title:(await tree.getSchematicPageInfo(page.uuid)).showTitleBlock};
  if(!a.exportPages)return row;
  const width=a.previewWidth;
  check(Number.isInteger(width) && width>=1200 && width<=2400,"preview width");
  const file=await eda.sch_ManufactureData.getPngFile("drawing.png",{width});
  const data=new Uint8Array(await file.arrayBuffer());
  check(data.length>0,"empty drawing");
  // Reserve the CLI envelope and at most three UTF-8 bytes per UTF-16 code unit.
  const budget=8*1024*1024-65536-3*JSON.stringify(row).length;
  check(budget>0,"page metadata exceeds response limit");
  const encoded=4*Math.ceil(data.length/3);
  // Large drawings arrive as a ZIP. Each request is read-only and bound
  // to the same schematic. Keep the final native directory and all CRCs.
  const zip=data.length>=4 && data[0]===80 && data[1]===75 && data[2]===3 && data[3]===4;
  const offset=a.offset??0;
  check(Number.isSafeInteger(offset) && offset>=0 && offset<data.length,"invalid preview offset");
  if(encoded>budget && !zip)return {oversize:true,encoded,budget};
  const count=3*Math.floor(budget/4);
  check(count>0 && (!offset || zip),"invalid preview segment");
  const end=Math.min(data.length,offset+count);
  let raw="";
  for(let i=offset;i<end;i+=8192)raw+=String.fromCharCode(...data.subarray(i,Math.min(end,i+8192)));
  row.preview=btoa(raw);
  if(offset || end<data.length)row.segment={offset,total:data.length};
  return row;
}
async function netlist() {
  check(sch.page.length===a.ids.length && sch.page.every((p,i)=>p.uuid===a.ids[i]),"page list");
  await sync();
  const file=await eda.sch_ManufactureData.getNetlistFile("review.enet","JLCEDA");
  const data=JSON.parse(await file.text());
  const rows=Object.values(data.components).map(c=>{
    const f=c.props;
    const pins=Object.entries(c.pinInfoMap).map(([n,t])=>{
      check(n===t.number && n===t.props["Pin Number"],"physical pin "+n);
      return [n,t.net||null,t.name];
    });
    return {ref:f.Designator,code:f["Supplier Part"],uid:f["Unique ID"],footprint:f.Footprint,pins};
  });
  const errors=await eda.sch_Drc.check(true,false,true);
  check(Array.isArray(errors),"no DRC");
  return {rows,drc:errors.map(r=>[r.type,r.rule,(r.primitives??[]).map(t=>t.name)])};
}
try {
  if(a.action==="setup")return await setup();
  if(a.action==="populate")return await populate();
  if(a.action==="connect")return await connect();
  if(a.action==="read")return await readPage();
  if(a.action==="netlist")return await netlist();
  throw Error("unknown operation");
} catch(e) {return {failure:String(e).slice(0,320)};}
