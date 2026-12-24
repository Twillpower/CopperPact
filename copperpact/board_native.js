// Only used by the approved fresh-board path. Input data never becomes code.
const a = __CLI__.args;
const D = eda.pcb_Document, C = eda.pcb_PrimitiveComponent, A = eda.pcb_PrimitiveAttribute;
const P = eda.pcb_PrimitivePolyline, L = eda.pcb_PrimitiveLine, V = eda.pcb_PrimitiveVia;
function check(v, reason) { if (!v) throw Error(reason); }
const id = v => v.getState_PrimitiveId();
const mil = um => um / 25.4;
const folio = a.pages !== undefined;

function matchSource(boards) {
  if (boards.length !== 1 || !a.pcb || boards[0].pcb?.uuid !== a.pcb) return false;
  const sch = boards[0].schematic, pages = sch?.page?.map(p=>p.uuid);
  if (!folio) return !!a.page && pages?.length === 1 && pages[0] === a.page;
  return !a.page && !!a.schematic && sch?.uuid === a.schematic &&
    Array.isArray(a.pages) && a.pages.length > 1 && a.pages.length === pages?.length &&
    new Set(pages).size === pages.length && new Set(a.pages).size === pages.length &&
    a.pages.every(p=>typeof p === "string" && p && pages.includes(p));
}

async function independentPads() {
  // 4.1.128 projects footprint lands into getAll() using component ID + local pad ID.
  // Match exact identities; no layer or net filter can safely distinguish a mechanical hole.
  const owned = new Set();
  for (const c of await C.getAll()) {
    for (const p of c.getState_Pads()) owned.add(id(c) + p.primitiveId);
  }
  return (await eda.pcb_PrimitivePad.getAll()).filter(p => !owned.has(id(p)));
}

async function viasByOwner() {
  const embedded = [], routed = [], owners = new Map();
  for (const c of await C.getAll()) {
    for (const p of c.getState_Pads()) {
      if (p.padNumber === p.primitiveId) owners.set(id(c)+p.primitiveId,p.net);
    }
  }
  for (const v of await V.getAll()) {
    const row = [id(v),v.getState_Net(),v.getState_X(),v.getState_Y(),
                 v.getState_Diameter(),v.getState_HoleDiameter()];
    if (owners.has(row[0])) {
      check(owners.get(row[0]) === row[1], "embedded via net");
      embedded.push(row);
    } else routed.push(row);
  }
  return {embedded,routed};
}

async function drillings() {
  const holes = [], holeDetails = [];
  for (const p of await independentPads()) {
    const hole = p.getState_Hole(), pad = p.getState_Pad();
    holes.push([id(p),p.getState_X(),p.getState_Y(),hole?.[1]]);
    holeDetails.push([id(p),p.getState_PadNumber(),p.getState_Layer(),p.getState_Net(),
                      p.getState_Metallization(),pad,hole,p.getState_PrimitiveLock()]);
  }
  return {holes,holeDetails};
}

async function lands() {
  const result = [];
  for (const c of await C.getAll()) {
    for (const pin of await c.getAllPins()) {
      const shape = pin.getState_Pad();
      result.push([c.getState_Designator(),pin.getState_PadNumber(),pin.getState_Net(),
        pin.getState_X(),pin.getState_Y(),pin.getState_Rotation(),pin.getState_Layer(),
        shape,pin.getState_Hole(),pin.getState_HoleRotation(),
        pin.getState_Metallization(),pin.getState_ParentComponentPrimitiveId(),id(pin)]);
    }
  }
  return result;
}

async function components() {
  const file = await eda.pcb_ManufactureData.getNetlistFile("board.enet","JLCEDA");
  const raw = JSON.parse(await file.text());
  const pins = Object.values(raw.components).map(({props:p, pinInfoMap:m}) => ({
    ref:p.Designator, uid:p["Unique ID"], code:p["Supplier Part"], footprint:p.Footprint,
    pins:Object.entries(m).map(([n,v]) => [n,v.net])
  }));
  const items = (await C.getAll()).map(c => ({
    ref:c.getState_Designator(), id:id(c), uid:c.getState_UniqueId(),
    footprint:c.getState_Footprint().uuid, x:c.getState_X(), y:c.getState_Y(),
    angle:c.getState_Rotation(), layer:c.getState_Layer(), locked:c.getState_PrimitiveLock(),
    pads:c.getState_Pads().map(p => [p.padNumber,p.net,p.primitiveId])
  }));
  return {pins,items};
}

async function emptyCopper() {
  if (folio) check(!(await independentPads()).length, "existing independent pads");
  const count = folio ? (await viasByOwner()).routed.length : (await V.getAll()).length;
  check(!(await P.getAll(undefined,11)).length && !(await L.getAll()).length &&
        !count && !(await eda.pcb_PrimitiveRegion.getAll()).length,
        "existing board geometry");
}

function markPath(polygon, row) {
  check(polygon && typeof polygon.getSource === "function", "missing mark polygon");
  const source = polygon.getSource();
  check(Array.isArray(source) && source.length === 5 && source[2] === "L" &&
        [0,1,3,4].every(i => Number.isFinite(source[i])), "invalid mark polygon");
  if (row) {
    // A polyline may be stored in reverse order. Never accept a closed or moved stroke.
    const matches = order => order.every((j,i) =>
      mil(row[i+1]-0.05) <= source[j] && source[j] <= mil(row[i+1]+0.05));
    check(matches([0,1,3,4]) || matches([3,4,0,1]), "changed mark polygon");
  }
  return source;
}

async function prepareMarks() {
  if (a.marks === undefined) return [];
  check(Array.isArray(a.marks) && a.marks.length > 0 && a.marks.length <= 128, "mark count");
  check(Array.isArray(a.board) && a.board.length === 4 && [...a.board].every(Number.isSafeInteger) &&
        a.board[0] === 0 && a.board[1] === 0, "mark board");
  const seen = new Set(), result = [];
  for (const row of a.marks) {
    check(Array.isArray(row) && row.length === 5 && [...row].every(Number.isSafeInteger), "mark row");
    const [width,x,y,u,v] = row;
    check(width >= 150 && width <= 250 && (x !== u || y !== v) &&
          Math.min(x,y,u,v,a.board[2]-x,a.board[2]-u,a.board[3]-y,a.board[3]-v) > width/2,
          "mark geometry");
    const key = (x < u || (x === u && y < v) ? [x,y,u,v] : [u,v,x,y]).join(",");
    check(!seen.has(key), "duplicate mark");
    seen.add(key);
    // Prepare all paths before creating even the outline. Use the same PCB frame as the border.
    const polygon = eda.pcb_MathPolygon.createPolygon([mil(x),mil(y),"L",mil(u),mil(v)]);
    markPath(polygon,row);
    result.push([polygon,mil(width)]);
  }
  const existing = await P.getAll(undefined,3);
  check(Array.isArray(existing) && existing.length === 0, "existing top silkscreen");
  return result;
}

const editor = eda.dmt_EditorControl;
let tab;
async function active() {
  const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
  check(tab && doc?.uuid === a.pcb && doc.tabId === tab, "PCB 已切换，停止自动操作");
}

async function stamp() {
  await active();
  const raw = await eda.sys_FileManager.getDocumentSource();
  check(typeof raw === "string" && raw.includes("\n"), "PCB 源码不可用");
  // An export can include embedded footprint documents before the PCB.
  // Only the volatile document header fields are excluded from comparisons.
  let count = 0;
  const source = raw.split("\n").map(line => {
    const i = line.indexOf("||");
    if (i < 0 || !line.includes('"DOCHEAD"') ||
        JSON.parse(line.slice(0,i).trim()).type !== "DOCHEAD") return line;
    const header = JSON.parse(line.slice(i+2).trimEnd().replace(/\|$/, ""));
    if (header.docType === "PCB") {
      check(header.uuid === a.pcb, "PCB 身份变化");
      count++;
    }
    delete header.client;
    delete header.updateTime;
    delete header.version;
    return JSON.stringify(header);
  }).join("\n");
  check(count === 1, "PCB 源码身份不唯一");
  let code = 2166136261;
  for (let i=0; i<source.length; i++) code=Math.imul(code^source.charCodeAt(i),16777619);
  await active();
  return [a.pcb,tab,source.length,code];
}

async function unchanged() {
  check(JSON.stringify(await stamp()) === JSON.stringify(a.live), "PCB 已被编辑，停止自动操作");
}

async function frame(created, empty=false) {
  if (a.op === "focus" || a.op === "import" || a.op === "place") {
    await active();
    let [l,b,r,t] = a.board.map(mil);
    if (a.op === "import" || (a.op === "focus" && a.unplaced)) {
      const items = await C.getAll();
      check(items.length, "PCB 未导入器件");
      const xs = items.map(c=>c.getState_X()), ys = items.map(c=>c.getState_Y());
      l = Math.min(...xs); r = Math.max(...xs);
      b = Math.min(...ys); t = Math.max(...ys);
    }
    const margin = Math.max(200,(r-l)/10,(t-b)/10);
    check(await editor.zoomToRegion(l-margin,r+margin,t+margin,b-margin,tab), "PCB 视图定位失败");
  }
  const baseline = await stamp();
  if (empty) {
    check(!(await C.getAll()).length, "existing components");
    await emptyCopper();
  }
  const observed = empty ? null : await readback(false);
  const current = await stamp();
  check(JSON.stringify(baseline) === JSON.stringify(current), "PCB 回读期间发生变化");
  return {created,observed,stamp:current};
}

async function run() {
  const visual = a.live !== undefined || a.op === "focus";
  check(!visual || !folio, "unexpected live folio");
  check(a.designatorMil === undefined || (!folio && a.op === "place" &&
        Number.isSafeInteger(a.designatorMil) && a.designatorMil > 42 && a.designatorMil <= 100),
        "invalid designator size");
  check(a.marks === undefined || a.op === "place", "unexpected marks");
  check(a.withMarks === undefined || ((visual || a.op === "read") && typeof a.withMarks === "boolean"),
        "unexpected mark readback");
  check(await eda.dmt_Project.waitForReady(undefined,40000), "project not ready");
  const boards = await eda.dmt_Board.getAllBoardsInfo();
  check(matchSource(boards), "board identity");
  if (a.live !== undefined) {
    check(Array.isArray(a.live) && a.live.length === 4 && a.op !== "focus","invalid PCB stamp");
    tab = a.live[1];
    await unchanged();
    if (a.op === "check") return {checked:true};
  } else {
    tab = await editor.openDocument(a.pcb);
    check(tab && await editor.waitForDocumentReady(tab) && await editor.activateDocument(tab), "open PCB");
    if (a.op === "focus") return await frame(null,a.empty);
  }
  const created = await operate();
  if (!visual) return created;
  if (a.op === "read" || a.op === "gerber") {
    await unchanged();
    return created;
  }
  return await frame(created);
}

async function operate() {
  if (folio && a.op === "persist") {
    check(await D.save(), "candidate save");
    return {saved:true};
  }
  if (a.op === "import") {
    check(!(await C.getAll()).length, "existing components");
    await emptyCopper();
    if (a.live) await unchanged();
    check(await D.importChanges(undefined,true), "import");
    if (a.live) await active();
    check(await D.save(), "import save");
    return a.live ? null : await components();
  }
  if (a.op === "place") {
    await emptyCopper();
    if (folio) {
      check(Array.isArray(a.holes) && a.holes.every(([name,x,y,d]) =>
        typeof name === "string" && name && [x,y,d].every(Number.isSafeInteger) && d>0 &&
        Math.min(x,y,a.board[2]-x,a.board[3]-y)>d/2), "mounting geometry");
    }
    const items = await C.getAll();
    const byId = new Map(items.map(c => [id(c),c]));
    const labels = (await A.getAll()).filter(v => v.getState_Key() === "Designator");
    const byOwner = new Map(labels.map(v => [v.getState_ParentPrimitiveId(),v]));
    check(items.length === a.points.length && byOwner.size === items.length &&
          labels.length === items.length && new Set(a.points.map(row => row[0])).size === items.length,
          "component count");
    for (const [k,ref,x,y,sx,sy,fontSize,lineWidth,rotation] of a.points) {
      const c = byId.get(k), v = byOwner.get(k);
      check([x,y,sx,sy].every(Number.isSafeInteger) && [0,90,180,270].includes(rotation) &&
            fontSize === (a.designatorMil ?? 42) && lineWidth === 7 &&
            c && c.getState_Designator() === ref && !c.getState_PrimitiveLock() &&
            c.getState_Layer() === 1 && c.getState_Rotation() === 0 && v &&
            !v.getState_PrimitiveLock() && v.getState_Value() === ref && v.getState_ValueVisible(),
            "component changed " + ref);
    }
    const strokes = await prepareMarks();
    const [l,b,r,t] = a.board.map(mil);
    const path = eda.pcb_MathPolygon.createPolygon([l,b,"L",r,b,r,t,l,t,l,b]);
    check(path, "board polygon");
    if (a.live) await unchanged();
    const outline = await P.create("",11,path,4,false);
    check(outline,"outline");
    for (const [k,ref,x,y,sx,sy,fontSize,lineWidth,rotation] of a.points) {
      if (a.live) await active();
      check(await C.modify(k,{x:mil(x),y:mil(y),rotation}), "move " + ref);
      const current = await C.get(k);
      check(current && current.getState_Layer() === 1 &&
            (current.getState_Rotation()+360)%360 === rotation, "rotation " + ref);
      if (a.live) await active();
      check(await A.modify(id(byOwner.get(k)),{x:mil(sx),y:mil(sy),rotation:0,fontSize,lineWidth}),
            "label " + ref);
    }
    const result = {outline:id(outline)};
    if (folio) {
      result.holes = [];
      for (const [name,x,y,d] of a.holes) {
        const item = await eda.pcb_PrimitivePad.create(12,name,mil(x),mil(y),0,
          ["ELLIPSE",mil(d),mil(d)],"",["ROUND",mil(d)],0,0,0,false,0);
        check(item, "mounting hole " + name);
        result.holes.push(id(item));
      }
    }
    if (strokes.length) {
      result.marks = [];
      for (const [polygon,width] of strokes) {
        if (a.live) await active();
        const item = await P.create("",3,polygon,width,false);
        const uid = item && id(item);
        check(typeof uid === "string" && uid.trim() && uid !== result.outline &&
              !result.marks.includes(uid), "mark creation " + result.marks.length);
        result.marks.push(uid);
      }
    }
    if (a.live) await active();
    check(await D.save(),"placement save");
    return result;
  }
  if (folio && a.op === "inspect") {
    const {embedded,routed} = await viasByOwner();
    check(!routed.length && !(await L.getAll()).length, "unexpected copper");
    return {...await components(),...await drillings(),lands:await lands(),embedded};
  }
  if (a.op === "lines" || a.op === "vias") {
    const ids = [];
    for (const [net,...v] of a.rows) {
      if (a.live) await active();
      let item;
      if (a.op === "lines") {
        const [side,w,x,y,u,z] = v;
        item = await L.create(net,side,mil(x),mil(y),mil(u),mil(z),mil(w),false);
      } else {
        const [x,y,diameter,drill] = v;
        item = await V.create(net,mil(x),mil(y),mil(drill),mil(diameter));
      }
      check(item,a.op+" "+ids.length);
      ids.push(id(item));
    }
    if (a.live) await active();
    check(await D.save(),"copper save");
    return {ids};
  }
  if (a.op === "read") return await readback(true);
  if (a.op === "gerber") return await gerber();
  throw Error("unknown board operation");
}

async function readback(final) {
    const labels = (await A.getAll()).filter(v => v.getState_Key() === "Designator").map(v => ({
      id:id(v), parentId:v.getState_ParentPrimitiveId(), key:v.getState_Key(), value:v.getState_Value(),
      keyVisible:v.getState_KeyVisible(), valueVisible:v.getState_ValueVisible(), layerId:v.getState_Layer(),
      x:v.getState_X(), y:v.getState_Y(), angle:v.getState_Rotation(), mirror:v.getState_Mirror(),
      reverse:v.getState_Reverse(), fontSize:v.getState_FontSize(), strokeWidth:v.getState_LineWidth(),
      locked:v.getState_PrimitiveLock()
    }));
    const border = [], extra = {};
    if (a.withMarks === true) {
      // A layer-filtered query in 4.1.128 can pair the first mark ID with the outline path.
      // Read intact objects in one pass. The caller checks each path against its creation ID.
      const rows = await P.getAll(), seen = new Set();
      check(Array.isArray(rows) && rows.length >= 2 && rows.length <= 129, "mark count");
      extra.marks = [];
      for (const p of rows) {
        const uid = id(p), layer = p.getState_Layer();
        check(typeof uid === "string" && uid.trim() && !seen.has(uid), "mark identity");
        seen.add(uid);
        if (layer === 11) border.push([uid,p.getState_Polygon().getSource()]);
        else {
          check(layer === 3, "unexpected polyline layer");
          extra.marks.push([uid,markPath(p.getState_Polygon())]);
        }
      }
      check(border.length === 1, "board outline count");
    } else {
      for (const p of await P.getAll(undefined,11)) border.push([id(p),p.getState_Polygon().getSource()]);
    }
    const lines = (await L.getAll()).map(l => [id(l),l.getState_Net(),l.getState_Layer(),
      l.getState_LineWidth(),l.getState_StartX(),l.getState_StartY(),l.getState_EndX(),l.getState_EndY()]);
    const viaRows = folio ? await viasByOwner() : null;
    const vias = folio ? viaRows.routed : (await V.getAll()).map(v => [id(v),v.getState_Net(),v.getState_X(),v.getState_Y(),
      v.getState_Diameter(),v.getState_HoleDiameter()]);
    if (!final) return {...await components(),labels,border,lines,vias,...extra};
    const rats = await D.getRatlines(), ratlines = rats.total;
    const drc = await eda.pcb_Drc.checkDetailed({includeGroups:true});
    if (folio) Object.assign(extra,await drillings(),{rats,embedded:viaRows.embedded,lands:await lands()});
    return {...await components(),labels,border,lines,vias,ratlines,drc,...extra};
}

async function gerber() {
    const file = await eda.pcb_ManufactureData.getGerberFile("Gerber");
    check(file && file.size > 0 && file.size <= 5500000, "Gerber size");
    const raw = new Uint8Array(await file.arrayBuffer());
    const table = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let data = "";
    for (let i=0; i<raw.length; i+=3) {
      const n = (raw[i]<<16) | (raw[i+1]<<8) | raw[i+2];
      data += table[n>>18] + table[n>>12&63] + (i+1<raw.length ? table[n>>6&63] : "=")
              + (i+2<raw.length ? table[n&63] : "=");
    }
    return {size:file.size,data};
}
try { return await run(); } catch (e) { return {failure:String(e)}; }
