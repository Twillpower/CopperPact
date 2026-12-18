// 仅由本轮新建的空工程调用。图元与器件参数来自固定设计，不执行用户文本。
const {action} = __CLI__.args;
const project = eda.dmt_Project;
const projectId = (await project.getCurrentProjectInfo()).uuid;
const boards = await eda.dmt_Board.getAllBoardsInfo();
if (boards.length !== 1 || boards[0].schematic?.page?.length !== 1)
  throw Error("expected one board and one page");
const sch = boards[0].schematic, page = sch.page[0];
const key = {projectId, schematicName:sch.name, pageName:page.name};
function checked(r) {
  if (!r?.ok) throw Error(JSON.stringify(r?.error));
  return r.value;
}

if (action === "read") {
  const editor = eda.dmt_EditorControl;
  const tab = await editor.openDocument(page.uuid);
  if (!tab || !await editor.waitForDocumentReady(tab) || !await editor.activateDocument(tab))
    throw Error("cannot activate page");
  checked(await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}));
  const file = await eda.sch_ManufactureData.getNetlistFile("LoadLab.enet", "JLCEDA");
  const parts = Object.values(JSON.parse(await file.text()).components).map(c => ({
    ref:c.props.Designator, part:c.props["Supplier Part"], value:c.props.Value,
    footprint:c.props.Footprint, uid:c.props["Unique ID"],
    pins:Object.fromEntries(Object.entries(c.pinInfoMap).map(([n,p]) => [n,p.net]))
  }));
  const rules = (await eda.sch_Drc.check(true, false, true)).map(x => [x.type, x.rule]);
  const png = await eda.sch_ManufactureData.getPngFile("LoadLab.png",{width:1800});
  const data = new Uint8Array(await png.arrayBuffer());
  let binary = "";
  for (let i=0; i<data.length; i+=8192)
    binary += String.fromCharCode(...data.subarray(i,i+8192));
  return {parts, rules, preview:btoa(binary)};
}
if (action !== "create") throw Error("unknown action");
const entries = [
  ["R1","C25810",180,550], ["R2","C21190",380,550], ["R3","C21190",580,550],
  ["R4","C25805",180,350], ["R5","C25804",580,350], ["J1","C124379",930,450]
];
const pins = {}, library = new Map();
for (const [designator,code,x,y] of entries) {
  if (!library.has(code)) library.set(code, await eda.lib_Device.getByLcscIds(code));
  const item = library.get(code);
  if (!item?.name || !item.libraryUuid) throw Error("missing " + code);
  const {primitiveId} = checked(await eda.sch_SourcePrimitiveComponent.add({
    ...key, designator, name:item.name, libraryUuid:item.libraryUuid, x, y
  }));
  const geometry = checked(await eda.sch_SourcePin.getGeometry({...key,primitiveId}));
  if (geometry.length !== (designator==="J1" ? 5 : 2)) throw Error("pin count " + code);
  for (const p of geometry) pins[designator+"."+p.pinNumber] = {x:p.x,y:p.y,side:p.side};
}

async function connect(net, start, end) {
  const a = pins[start];
  const [dx,dy] = {left:[-80,0],right:[80,0],top:[0,60],bottom:[0,-60]}[a.side];
  const b = end ? pins[end] : {x:a.x+dx,y:a.y+dy};
  if (end && (a.y !== b.y || dx*(b.x-a.x) <= 0 || a.side === b.side))
    throw Error("unexpected geometry " + JSON.stringify(pins));
  checked(await eda.sch_SourcePrimitiveWire.add({...key, line:[a.x,a.y,b.x,b.y], net}));
}
await connect("DAC_BUF","R1.1");
await connect("SET_MID","R1.2","R2.1");
await connect("I_SET","R2.2","R3.1");
await connect("AGND","R3.2");
await connect("DUT_POS","R4.1");
await connect("V_DIV","R4.2","R5.1");
await connect("AGND","R5.2");
for (const [i,net] of ["DAC_BUF","I_SET","AGND","V_DIV","DUT_POS"].entries())
  await connect(net,"J1."+(i+1));
for (const [x,y,text] of [
  [80,720,"CopperPact    /    LoadLab 30    /    模拟前端分压网络    /    待审草案"],
  [80,610,"01    设流分压    1 : 20"],
  [80,500,"R1 + R2 = 19 kΩ      理想空载    DAC_BUF = 2 V    →    I_SET = 100 mV"],
  [80,410,"02    电压采样    1 : 12"],
  [80,300,"理想空载    DUT_POS = 24 V    →    V_DIV = 2 V"],
  [810,530,"03    信号边界    /    J1"],
  [810,380,"AGND 为模拟参考点"],
  [80,210,"仅供连接审查    /    无功率级与保护电路    /    禁止上电"]
]) checked(await eda.sch_SourcePrimitiveText.add({...key,x,y,text}));
checked(await eda.sch_SourceDocument.waitForPersistReady({projectId}));
return {pins};
