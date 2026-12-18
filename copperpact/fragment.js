// 仅由本轮新建的空工程调用。图元与器件参数来自固定设计，不执行用户文本。
const {action,stage="divider"} = __CLI__.args;
const power = stage === "power";
const feedback = stage === "feedback" || power;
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
    mpn:c.props["Manufacturer Part"], package:c.props["Supplier Footprint"],
    pins:Object.fromEntries(Object.entries(c.pinInfoMap).map(([n,p]) => [n,p.net]))
  }));
  const checks = await eda.sch_Drc.check(true, false, true);
  const rules = checks.map(x => [x.type, x.rule]);
  const affected = checks.map(x => (x.primitives ?? []).map(p => p.name));
  const png = await eda.sch_ManufactureData.getPngFile("LoadLab.png",{width:feedback ? 2400 : 1800});
  const data = new Uint8Array(await png.arrayBuffer());
  let binary = "";
  for (let i=0; i<data.length; i+=8192)
    binary += String.fromCharCode(...data.subarray(i,i+8192));
  return {parts, rules, affected, preview:btoa(binary)};
}
if (action !== "create") throw Error("unknown action");
const entries = feedback ? [
  ["R1","C25810",155,680], ["R2","C21190",335,680], ["R3","C21190",515,680],
  ["R4","C25805",155,590], ["R5","C25804",515,590], ["J1","C124379",795,640],
  ["J2","C124376",1030,640], ["U1","C5118858",200,450],
  ["C1","C1591",200,365], ["R6","C21190",500,465], ["C2","C1591",710,465],
  ["R7","C22775",710,365], ["R8","C17900",940,365]
] : [
  ["R1","C25810",180,550], ["R2","C21190",380,550], ["R3","C21190",580,550],
  ["R4","C25805",180,350], ["R5","C25804",580,350], ["J1","C124379",930,450]
];
if (power) entries.push(
  ["J3","C8465",80,275], ["F1","C27515",250,265], ["D1","C19229",420,265,180],
  ["K1","C53562",635,255], ["Q1","C3290688",900,245], ["R9","C2994645",1020,225],
  ["J4","C8465",80,145], ["D2","C2099",270,125]
);
const pins = {}, library = new Map();
for (const [designator,code,x,y,rotation=0] of entries) {
  if (!library.has(code)) library.set(code, await eda.lib_Device.getByLcscIds(code));
  const item = library.get(code);
  if (!item?.name || !item.libraryUuid) throw Error("missing " + code);
  // 不同二极管的库引脚编号相反，核对实际符号的极性后才能接线。
  const roles = {U1:["OutA","-InA","+InA","-Vs","+InB","-InB","OutB","+Vs"],
                 D1:["A","K"], D2:["K","A"], Q1:["G","D","S"]}[designator];
  if (roles) {
    const symbol = await eda.lib_Symbol.getGeometry(item.symbol.uuid,item.symbol.libraryUuid);
    if (!roles.every((name,i) => symbol?.pins.some(p => p.pinNumber === String(i+1) && p.pinName === name)))
      throw Error("pin role mismatch " + designator);
  }
  const {primitiveId} = checked(await eda.sch_SourcePrimitiveComponent.add({
    ...key, designator, name:item.name, libraryUuid:item.libraryUuid, x, y, rotation
  }));
  const geometry = checked(await eda.sch_SourcePin.getGeometry({...key,primitiveId}));
  const count = {J1:5,J2:3,U1:8,K1:4,Q1:3}[designator] ?? 2;
  if (geometry.length !== count) throw Error("pin count " + code);
  for (const p of geometry) pins[designator+"."+p.pinNumber] = {x:p.x,y:p.y,side:p.side};
}

async function connect(net, start, end) {
  const a = pins[start];
  const [dx,dy] = {left:[-80,0],right:[80,0],top:[0,60],bottom:[0,-60]}[a.side];
  const b = end ? pins[end] : {x:a.x+dx,y:a.y+dy};
  if (end && (a.y !== b.y || a.x >= b.x || a.side === "left" || b.side === "right"))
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
async function label(ref, nets) {
  for (const [i,net] of nets.entries()) await connect(net,ref+"."+(i+1));
}
if (feedback) {
  await label("J2",["AUX_12V","AGND","DAC_RAW"]);
  await label("U1",["DAC_BUF","DAC_BUF","DAC_RAW","AGND","I_SET","FB_NEG","GATE_DRIVE","AUX_12V"]);
  await label("C1",["AUX_12V","AGND"]);
  await connect("SH_HI","R6.1");
  await connect("FB_NEG","R6.2","C2.1");
  await connect("GATE_DRIVE","C2.2");
  await connect("GATE_DRIVE","R7.1");
  await connect("GATE","R7.2","R8.1");
  await connect("SH_HI","R8.2");
}
if (power) {
  await label("J3",["INPUT_POS","AGND"]);
  await connect("INPUT_POS","F1.1");
  await connect("DUT_POS","F1.2","D1.1");
  await connect("REV_OK","D1.2","K1.4");
  await connect("LOAD_D","K1.3","Q1.2");
  await connect("GATE","Q1.1");
  await connect("SH_HI","Q1.3","R9.1");
  await connect("AGND","R9.2");
  await connect("AUX_12V","K1.1");
  await connect("COIL_LOW","K1.2");
  await label("J4",["COIL_LOW","AGND"]);
  await label("D2",["AUX_12V","COIL_LOW"]);
}
const notes = feedback ? [
  [55,775,"CopperPact   /   LoadLab 30      " + (power ? "恒流与功率输入" : "恒流反馈片段") + "    ·    连接审查    ·    禁止上电"],
  [55,730,"01    设流  1 / 20     ·     端电压采样  1 / 12"],
  [675,730,"02    测试点    J1 仅测量，禁止供电"],
  [915,730,"03    独立辅助电源与 DAC 输入"],
  [55,520,"04    U1A 跟随    /    U1B 误差放大"],
  [395,520,"05    分流反馈与补偿    ·    R6 × C2 = 100 µs，待验证"],
  [605,415,"06    栅极隔离及栅源下拉"],
  ...(power ? [
    [55,310,"07    DUT 输入    /    F1 保险    /    D1 防反接    /    K1 常开"],
    [790,310,"08    Q1 线性耗散    /    R9 低侧取样  50 mΩ"],
    [165,175,"09    J4 外部关断驱动    /    D2 线圈续流"],
    [165,75,"保护与锁存未接入，禁止短接或上电"]
  ] : [[55,265,"未接功率管及分流器    /    GATE、SH_HI 为待接节点    /    禁止上电"]])
] : [
  [80,720,"CopperPact    /    LoadLab 30    /    模拟前端分压网络    /    待审草案"],
  [80,610,"01    设流分压    1 : 20"],
  [80,500,"R1 + R2 = 19 kΩ      理想空载    DAC_BUF = 2 V    →    I_SET = 100 mV"],
  [80,410,"02    电压采样    1 : 12"],
  [80,300,"理想空载    DUT_POS = 24 V    →    V_DIV = 2 V"],
  [810,530,"03    信号边界    /    J1"],
  [810,380,"AGND 为模拟参考点"],
  [80,210,"仅供连接审查    /    无功率级与保护电路    /    禁止上电"]
];
for (const [x,y,text] of notes) checked(await eda.sch_SourcePrimitiveText.add({...key,x,y,text}));
checked(await eda.sch_SourceDocument.waitForPersistReady({projectId}));
return {pins};
