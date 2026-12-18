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

async function activate() {
  const editor = eda.dmt_EditorControl;
  const tab = await editor.openDocument(page.uuid);
  if (!tab || !await editor.waitForDocumentReady(tab) || !await editor.activateDocument(tab))
    throw Error("cannot activate page");
  checked(await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:60000}));
}
if (action === "read") {
  await activate();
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
  const frames = (await eda.sch_PrimitiveRectangle.getAll()).map(r =>
    [r.getState_TopLeftX(),r.getState_TopLeftY(),r.getState_Width(),r.getState_Height()]);
  const texts = (await eda.sch_PrimitiveText.getAll()).map(t =>
    [t.getState_X(),t.getState_Y(),t.getState_Content(),t.getState_FontSize()]);
  const wires = (await eda.sch_PrimitiveWire.getAll()).map(w => w.getState_Line());
  return {parts, rules, affected, frames, texts, wires, preview:btoa(binary)};
}
if (action !== "create") throw Error("unknown action");
const blocks = [], notes = [], entries = [];
function block(x,top,w,h,title,caption) {
  blocks.push([x,top,w,h]);
  notes.push([x+14,top-19,"0"+blocks.length+"   "+title,14],
             [x+14,top-h+16,caption,9]);
}
const top = feedback ? 750 : 645;
block(35,top,270,240,feedback ? "辅助输入与测试接口" : "测试接口","J1  仅供测量，禁止供电");
entries.push(["J1","C124379",155,top-(feedback ? 85 : 120)]);
if (feedback) entries.push(["J2","C124376",155,575],["C1","C1591",245,600,270]);

block(315,top,350,240,"恒流设定   /   1 : 20","DAC_BUF  2 V     →     I_SET  100 mV    （空载）");
entries.push(["R1","C25810",425,top-90],["R2","C21190",535,top-90],
             ["R3","C21190",585,top-135,270]);
if (feedback) {
  block(675,750,460,240,"缓冲与恒流反馈","U1A  跟随       U1B  误差放大       R6 × C2 = 100 µs，待验证");
  entries.push(["U1","C5118858",855,655],["R6","C21190",895,575],["C2","C1591",1000,620,90]);
}
const vx = feedback ? 35 : 675, vy = feedback ? 500 : top;
block(vx,vy,feedback ? 270 : 300,feedback ? 280 : 240,"端电压采样   /   1 : 12",
      "DUT_POS  24 V     →     V_DIV  2 V    （空载）");
entries.push(["R4","C25805",vx+115,vy-95],["R5","C25804",vx+175,vy-140,270]);
if (power) {
  block(315,500,475,280,"功率输入与常开继电器","F1  保险     D1  防反接     D2  续流     J4  线圈低端接口，驱动待接");
  entries.push(["J3","C8465",365,365,180],["F1","C27515",465,405],
               ["D1","C19229",565,405,180],["K1","C53562",680,395],
               ["D2","C2099",680,325],["J4","C8465",485,310,270]);
}
const gx = power ? 800 : 315;
if (feedback) {
  block(gx,500,340,280,power ? "栅极驱动与低侧取样" : "栅极隔离与下拉",
        power ? "R8  栅源下拉     R9  分流取样，50 mΩ" : "GATE、SH_HI  预留给功率级");
  entries.push(["R7","C22775",gx+125,400],["R8","C17900",gx+175,360,270]);
  if (power) entries.push(["Q1","C3290688",1055,400],["R9","C2994645",1055,300,270]);
}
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

// 物理引脚取自库的实际几何。折线拐点与分支采用同一画布坐标。
function path(...points) {
  const line = points.flatMap(p => typeof p === "string" ? [pins[p].x,pins[p].y] : p);
  for (let i=2; i<line.length; i+=2) {
    const dx = Math.abs(line[i]-line[i-2]), dy = Math.abs(line[i+1]-line[i-1]);
    if ((dx===0)===(dy===0) || dx+dy>100)
      throw Error("unexpected geometry " + JSON.stringify({line,pins}));
  }
  return line;
}
async function group(net,...paths) {
  const line = paths.length === 1 ? paths[0] : paths;
  checked(await eda.sch_SourcePrimitiveWire.add({...key,line,...(net ? {net} : {})}));
}
async function wire(net,...points) {
  await group(net,path(...points));
}
async function stub(net,ref,length=75) {
  const {x,y,side} = pins[ref];
  const [dx,dy] = {left:[-length,0],right:[length,0],top:[0,length],bottom:[0,-length]}[side];
  await wire(net,ref,[x+dx,y+dy]);
}
async function supply(ref,up=false,offset=0) {
  const {x,y} = pins[ref], end = [x+offset,y+(up ? 20 : -20)];
  await wire(null,ref,...(offset ? [[x+offset,y]] : []),end);
  checked(await eda.sch_SourcePrimitiveComponent.addNetFlag({...key,
    type:up ? "Power" : "AnalogGround",net:up ? "AUX_12V" : "AGND",x:end[0],y:end[1]}));
}
for (const [i,net] of ["DAC_BUF","I_SET","AGND","V_DIV","DUT_POS"].entries())
  await stub(net,"J1."+(i+1));
async function divider(a,b,output) {
  const point = [pins[b+".1"].x,pins[a+".2"].y];
  await group(output,path(point,[point[0]+45,point[1]]),path(a+".2",point,b+".1"));
  await supply(b+".2");
}
await stub("DAC_BUF","R1.1");
await wire("SET_MID","R1.2","R2.1");
await divider("R2","R3","I_SET");
await stub("DUT_POS","R4.1");
await divider("R4","R5","V_DIV");

if (feedback) {
  await supply("J2.1",true,-25);
  await stub("AGND","J2.2");
  await stub("DAC_RAW","J2.3");
  await supply("C1.1",true);
  await supply("C1.2");
  await group("DAC_BUF",path([710,670],[790,670],"U1.1"),path("U1.2",[790,660],[790,670]));
  await stub("DAC_RAW","U1.3");
  await supply("U1.4",false,-20);
  const [set,negative,drive] = ["U1.5","U1.6","U1.7"];
  await stub("I_SET",set,50);
  await group("FB_NEG",path(negative,[970,pins[negative].y],[970,575]),path("R6.2",[970,575],[1000,575],"C2.1"));
  await wire("GATE_DRIVE",drive,[1000,660],"C2.2");
  await supply("U1.8",true,20);
  await stub("SH_HI","R6.1",60);
  await stub("GATE_DRIVE","R7.1",90);
  const junction = [gx+175,400];
  await group("GATE",path(junction,power ? "Q1.1" : [gx+220,400]),path("R7.2",junction,"R8.1"));
  if (power) {
    await wire("LOAD_D",[1115,440],[1055,440],"Q1.2");
    await group("SH_HI",path([1055,330],[975,330],"R8.2"),path("Q1.3",[1055,330],"R9.1"));
    await supply("R9.2");
  } else {
    await wire("SH_HI",[gx+225,320],[gx+175,320],"R8.2");
  }
}
if (power) {
  await wire("INPUT_POS","F1.1",[370,405],"J3.1");
  await wire(null,"J3.2",[360,395],[335,395],[335,350]);
  checked(await eda.sch_SourcePrimitiveComponent.addNetFlag({...key,type:"AnalogGround",net:"AGND",x:335,y:350}));
  await wire("DUT_POS","F1.2","D1.1");
  await wire("REV_OK","D1.2","K1.4");
  await stub("LOAD_D","K1.3",40);
  await group(null,path([570,345],[570,325],[610,325]),path("K1.1",[610,385],[610,325],"D2.1"));
  checked(await eda.sch_SourcePrimitiveComponent.addNetFlag({...key,type:"Power",net:"AUX_12V",x:570,y:345}));
  await group("COIL_LOW",path([675,265],[755,265],[755,325]),path("K1.2",[755,385],[755,325],"D2.2"));
  await stub("COIL_LOW","J4.1",85);
  await supply("J4.2",false,-25);
}
checked(await eda.sch_SourceDocument.waitForPersistReady({projectId}));
// 画布接口支持指定标题字号。先等源数据同步，保存后在下一会话复查。
await activate();
const header = feedback ? 780 : 675;
notes.push([35,header,"LoadLab 30     /     "+(power ? "恒流电子负载" : feedback ? "恒流反馈" : "模拟前端分压"),18],
           [810,header,"连接审查    ·    禁止上电",13,"#AC391F"],
           [45,155,"设计说明",13],
           [45,122,power ? "独立保护、故障锁存和继电器驱动尚未接入。" :
             feedback ? "未接功率管、分流器及独立保护。" : "仅包含双分压网络和测量接口。",10],
           [45,95,"AGND 为模拟参考点。同名网络跨区相连。",10]);
for (const [x,y,w,h] of blocks)
  await eda.sch_PrimitiveRectangle.create(x,y,w,h,0,0,"#6E899B","none",1);
for (const [x,y,text,size,color] of notes)
  await eda.sch_PrimitiveText.create(x,y,text,0,color ?? (size>10 ? "#154662" : "#416477"),null,size,size>10);
if (!await eda.sch_Document.save()) throw Error("layout save failed");
checked(await eda.sch_SourceDocument.waitForPersistReady({projectId}));
return {pins};
