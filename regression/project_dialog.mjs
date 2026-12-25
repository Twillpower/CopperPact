// Exercise the complete plugin script without a companion, model or EDA.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Script} from "node:vm";

const html = await readFile(new URL("../copperpact/assistant.html", import.meta.url), "utf8");
const source = html.split("<script>")[1].split("</script>")[0];
const calls = [], ids = new Map();
const $ = id => ids.get(id);
function element(tag) {
  return {
    tag, children: [], value:"", style:{}, dataset:{}, textContent:"", maxLength:2000,
    classList:{toggle(){},add(){}},
    append(child) { this.children.push(child); },
    replaceChildren(...nodes) { this.children = nodes; },
    get firstElementChild() { return this.children[0]; },
    get lastElementChild() { return this.children.at(-1); },
    querySelector(tag) { return this.children.find(n => n.tag === tag); },
    querySelectorAll(t) { return this.children.filter(n => n.tag === t); },
    setAttribute(k,v) { this[k] = v; },
    closest(selector) { return selector.includes("#live") && this.id?.startsWith("live") ? this : null; },
    focus() { this.focused = true; },
    scrollIntoView() { this.scrolled = true; },
    click() { assert(!this.disabled && !this.hidden); return this.onclick(); }
  };
}
for (const [,tag,attrs,id] of html.matchAll(/<(\w+)([^<>]*?\bid="([^"]+)"[^<>]*)>/g)) {
  ids.set(id,Object.assign(element(tag),{id,hidden:attrs.includes("hidden")}));
}
$("mode").append(element("option"));
$("liveModel").append(element("option"));
$("pairing").append(element("h1"));
for (const [,command] of html.matchAll(/<button data-command="([^"]+)"/g)) {
  const b = element("button");
  b.dataset.command = command;
  $("liveButtons").append(b);
}
const document = {
  body:element("body"),
  documentElement:{hasAttribute:() => false},
  getElementById:$, createElement:element, createTextNode:textContent => ({textContent}),
  querySelectorAll:() => [...ids.values()].filter(n => ["button","input","textarea","select"].includes(n.tag))
};
function find(node,match) {
  return [node,...node.children.flatMap(child => find(child,match))].filter(match);
}
const button = (id,text) => find($(id),n => n.tag === "button" && n.textContent === text)[0];
const command = name => $("liveButtons").children.find(n => n.dataset.command === name);
let snapshot, live;
async function fetch(url,options) {
  const endpoint = url.split("/").at(-1), body = JSON.parse(options.body);
  assert(["action","state","live"].includes(endpoint));
  if (endpoint !== "state") calls.push(body);
  return {ok:true,json:async () => endpoint === "state" ? snapshot :
    endpoint === "live" ? {...live,seq:body.seq+1} : {}};
}
const sdk = {sys_ClientUrl:{request(url,method,body,{headers}) {
  assert.equal(headers["X-CopperPact-Client"],"eda");
  assert.equal(method,"POST");
  return fetch(url,{body});
}}};
const context = {document,eda:sdk,clearTimeout,setTimeout};
const ui = new Script(source+"\n({render,run,displayLive,bind:()=>watching=1})",
                      {filename:"assistant.html"}).runInNewContext(context);
const base = {stage:"start",history:[],project:"plot-1",revision:"r1",model_calls:2};
const project = {id:"alpha",name:"整机 A",source:null,folder:"folderA",artifacts:[],
  documents:[{title:"目录",path:"README.md",content:"# 目录\n\n- [设计原则](docs/p.md)\n- [外链](https://invalid.example/)"},
             {title:"设计原则",path:"docs/p.md",content:"<img src=external>"}],
  knowledge:[{id:"k1",kind:"principle",text:"分开供电"},{id:"k2",kind:"decision",text:"另一项"}]};
const selected = {...base,revision:"r2",workspace:{current:project,thread:"t1",questions:[]}};
const initial = {...base,workspace:{current:null,projects:[project]}};
const settle = () => new Promise(resolve => setImmediate(resolve));
const last = expected => {
  assert.equal(calls.length,1);
  assert.deepEqual(calls.pop(),expected);
};

// First connection never opens a conversation or sends project text.
snapshot = initial;
await ui.run();
assert(!$("projects").hidden && $("editor").hidden && $("chat").hidden);
await $("importProject").click();
last({action:"project_import",revision:"r1"});
assert(!$("projects").hidden);
snapshot = selected;
$("newName").value = "  整机 A  ";
$("newProject").onsubmit({preventDefault(){}});
await settle();
last({action:"project_create",name:"整机 A",revision:"r1"});
assert(!$("editor").hidden && $("projects").hidden);
assert.equal($("projectName").textContent,"整机 A");
ui.render(selected,{returning:true});
assert(!$("continue").hidden && $("editor").hidden);
$("resume").click();
assert(!$("editor").hidden);
assert.equal($("text").value,"");
const boxes = find($("carry"),n => n.type === "checkbox");
assert.equal(boxes.length,2);
assert(boxes.every(n => !n.checked));
boxes[0].checked = true;
button("carry","填入输入框").click();
assert.equal($("text").value,"分开供电");
$("text").value += "，允许调整";
$("feed").scrollTop = 72;
$("docs").click();
assert(!$("library").hidden && $("chat").hidden);
assert.equal($("docBody").querySelectorAll("button").length,1);
button("docBody","设计原则  ›").click();
assert.equal($("docPath").textContent,"docs/p.md");
assert.equal($("docBody").firstElementChild.textContent,"<img src=external>");
assert.equal(calls.length,0);
button("records","更正").click();
assert.equal($("note").value,"分开供电");
$("note").value = "重新确认供电";
snapshot = {...selected,revision:"r3"};
await $("saveNote").click();
last({action:"project_note",text:"重新确认供电",kind:"principle",replaces:"k1",revision:"r2"});
assert(!$("library").hidden);
$("docs").click();
assert.equal($("feed").scrollTop,72);
assert.equal($("text").value,"分开供电，允许调整");
$("mode").value = "codex";
const prompts = [
  {text:"选择接线方式？",options:["选项甲","选项乙"]},
  {text:"最高速率？",source:"补充速率和其他条件？",template:"最高速率 {值} bps",options:[]},
  {text:"其他条件？",options:[]}
];
const asking = {...selected,stage:"input",revision:"r4",
  history:[{role:"assistant",text:prompts.map(p=>p.source || p.text).join("\n")}],
  workspace:{...selected.workspace,questions:prompts}};
snapshot = asking;
$("send").click();
await settle();
last({action:"send",model:"codex",text:"分开供电，允许调整",revision:"r3"});
assert(!$("questions").hidden);
assert.equal($("messages").children.length,0);
const fields = find($("questions"),n => n.tag === "textarea");
assert(fields.every(f => !f.value));
button("questions","选项乙").click();
fields[1].value = "9600";
fields[2].value = "自填";
button("questions","填入输入框").click();
assert.equal($("text").value,"选项乙\n最高速率 9600 bps\n自填");
assert.equal(calls.length,0);
$("leave").click();
assert(!$("draftGuard").hidden);
$("keepDraft").click();
assert($("text").value.includes("自填"));
$("leave").click();
snapshot = {...initial,revision:"r5",project:"plot-2"};
await $("discard").click();
last({action:"project_leave",revision:"r4"});
assert($("editor").hidden && !$("projects").hidden);
assert.equal($("text").value,"");
assert.equal($("mode").value,"local");
assert.equal($("docBody").children.length,0);
assert.equal($("questions").children.length,0);
snapshot = {...selected,workspace:{...selected.workspace,thread:"t2"}};
await $("recent").children[0].click();
last({action:"project_open",id:"alpha",revision:"r5"});
assert(!$("chat").hidden && !$("editor").hidden);
snapshot = {...selected,revision:"r6",workspace:{...selected.workspace,thread:"t3",current:{
  ...project,artifacts:[{id:"f1",name:"保留副本",can_resume:false},{id:"f2",name:"归档图稿",can_resume:true}]
}}};
$("mode").value = "codex";
await $("reset").click();
last({action:"reset",revision:"r2"});
assert.equal($("mode").value,"local");
assert(find($("carry"),n => n.type === "checkbox").every(n => !n.checked));
$("docs").click();
$("note").value = "需要进一步确认";
$("kind").value = "question";
await $("saveNote").click();
last({action:"project_note",kind:"question",text:"需要进一步确认",revision:"r6"});
assert.equal(find($("artifacts"),n => n.tag === "button").length,1);
snapshot = {...selected,revision:"r7",workspace:{...selected.workspace,thread:"t4"}};
await button("artifacts","续接核验版").click();
last({action:"project_resume",id:"f2",revision:"r6"});
assert(!$("chat").hidden && $("library").hidden);
ui.render({...snapshot,eda:true});
$("docs").click();
assert(!$("priorDrawing").hidden);
await $("attach").click();
last({action:"project_attach",revision:"r7"});

// A changed project in another client also invalidates any local drafts.
$("text").value = "旧项目";
ui.render({...selected,workspace:{thread:"new",current:{...project,id:"beta",name:"整机 B",knowledge:[]}}});
assert.equal($("text").value,"");
assert.equal($("carry").children.length,0);
assert.equal($("projectName").textContent,"整机 B");
ui.render(base);
assert(!$("editor").hidden && !$("legacy").hidden && $("docs").hidden);

const plan = {...base,eda:true,stage:"preview",approval:"12345678901234",integrated:true,
  spec:{source:"src",target:"dst",rate_bps:900,mv:3000,logic_mv:3000,available_ma:25},
  profile:{name:"示意",connectors:[]},selected:{},rail:{allocated_ma:5},
  preview:{pin_count:3,source:"basis",parts:[
    {ref:"K7",name:"X",code:"A7",pins:["P",null,"P"],roles:["a","b","c"]}]}};
ui.render(plan);
assert.equal(find($("cards"),n => n.tag === "canvas").length,0);
assert(find($("cards"),n => n.textContent === "K7.1  /  K7.3").length);
assert(find($("cards"),n => n.textContent?.includes("b  →  NC")).length);
assert.equal(calls.length,0);
snapshot = {...plan,stage:"complete"};
await button("cards","在 EDA 分步绘制").click();
last({action:"create",approval:plan.approval,revision:"r1"});
ui.render({...plan,manual_operation:"manual_read"});
assert(button("cards","确认重开核对手改"));
assert(!button("cards","在 EDA 分步绘制"));
ui.render({...plan,integrated:false,foreground:true});
assert(!button("cards","在 EDA 分步绘制"));
assert(!button("cards","确认后台新建独立 EDA 工程"));
ui.render({...plan,integrated:false,foreground:false});
assert(button("cards","确认后台新建独立 EDA 工程"));
ui.render({...plan,eda:false});
assert(!button("cards","在 EDA 分步绘制"));

// Opening a saved checkpoint or reading an older project does not start drawing.
const pending = {name:"本机草图",id:"cp1",index:3,total:8,next:"放置 I/O"};
const ready = {...selected,integrated:true,eda:true,
  workspace:{...selected.workspace,current:{...project,checkpoints:[pending]}}};
const inspection = {...ready,stage:"checkpoint",revision:"r8",approval:"alpha-1-2-3-4-5-6",
  preview:plan.preview,checkpoint:{...pending,completed:"已画输入级",legacy:false,sha256:"z".repeat(64)}};
ui.render(ready);
assert(!$("checkpoints").hidden && $("checkpoints").open);
assert(find($("checkpoints"),n=>n.textContent.includes("3 / 8")).length);
snapshot = inspection;
await button("checkpoints","核对断点").click();
last({action:"project_checkpoint",id:"cp1",revision:"r2"});
assert($("editor").hidden);
assert(find($("cards"),n=>n.textContent.includes("已画输入级")).length);
assert(find($("cards"),n=>n.textContent.includes("放置 I/O")).length);
assert(!button("cards","在 EDA 分步绘制"));
await button("cards","确认恢复并等待审核").click();
last({action:"create",approval:inspection.approval,revision:"r8"});
ui.render(ready);
$("docs").click();
snapshot = {...inspection,checkpoint:{...inspection.checkpoint,legacy:true}};
await button("savedDrawings","选择本机未完成工程").click();
last({action:"project_recover",revision:"r2"});
assert($("library").hidden && !$("chat").hidden);
assert(find($("cards"),n=>n.textContent.includes("历史进度")).length);
ui.render({...inspection,eda:false});
assert($("savedDrawings").hidden && !button("cards","确认恢复并等待审核"));
ui.render({...inspection,workspace:selected.workspace});
assert(!button("cards","确认恢复并等待审核"));
ui.render({...inspection,checkpoint:null});
assert(!button("cards","确认恢复并等待审核"));
const verified = {...ready,preview:plan.preview,stage:"verified",output:{
  folder:"saved",verified:true,checks:{readback_reference:0,binding:0,drc:0}
}};
ui.render(verified);
assert(button("cards","查看原生图"));
assert.equal(calls.length,0);

// A PCB checkpoint has a separate read-only selection and its own approval.
const boardPoint = {...pending,kind:"pcb",id:"board-1",name:"布线",completed:"已放置",next:"连接输出",
  sha256:"5".repeat(64)};
const boardProject = {...ready,workspace:{...ready.workspace,current:{...project,checkpoints:[boardPoint]}}};
const board = {native:true,foreground:true,image:"<svg/>",cam_check:{parts:1,placements:1,holes:2},
  nets:2,lines:2,vias:0,rules:{width:200,clearance:200},placements:[["K7",1000,2000,"Top",90]],
  approval:"board-confirmation",board_sha256:"6".repeat(64)};
const boardState = {...verified,workspace:boardProject.workspace,board,revision:"board-2"};
const board_defaults = {edge:2200,gap:1800,width:240,clearance:210,grid:250,step:200,
  mask:50,limit:120000,bridge:{diameter:800,drill:400,ring:175,clearance:220}};
const guided = {...verified,board_defaults};
const proposed = {...boardState,board_defaults,board_guide:{summary:"按指定板框"}};
ui.render(guided);
assert($("mode").hidden && !$("topic").hidden && $("topic").value==="board");
assert(button("cards","导入板级约束 · 原生副本预览"));
assert(find($("cards"),n=>n.textContent==="0.24 / 0.21").length);
assert(!button("cards","在 EDA 分步绘制 PCB"));
snapshot = proposed;
await button("cards","推荐并预览").click();
last({action:"board_guide",text:"自动推荐",native:true,revision:"r2"});
assert(button("cards","在 EDA 分步绘制 PCB"));
assert(find($("cards"),n=>n.textContent==="按指定板框").length);
button("cards","自己描述").click();
assert($("text").focused);
const selects = find($("cards"),n=>n.tag==="select");
selects[0].value = "K7";
selects[1].value = "右";
button("cards","填入对话").click();
assert.equal($("text").value,"K7 放右侧");
assert.equal(calls.length,0);
$("mode").value = "codex";
$("text").value = "37 × 22 mm，K7 靠右";
await button("cards","在 EDA 分步绘制 PCB").click();
assert.equal(calls.length,0);
await $("send").click();
last({action:"board_guide",text:"37 × 22 mm，K7 靠右",native:true,revision:"board-2"});
assert.equal($("text").value,"");
snapshot = {...guided,board_only:true,error:"需要更正"};
$("text").value = "缺少单位";
await $("send").click();
last({action:"board_guide",text:"缺少单位",native:true,revision:"board-2"});
assert.equal($("text").value,"缺少单位");
assert($("topic").disabled);
assert(!button("cards","在 EDA 分步绘制 PCB"));
$("text").value = "";
ui.render({...guided,eda:false});
snapshot = guided;
await button("cards","宽松推荐").click();
last({action:"board_guide",text:"宽松",native:false,revision:"r2"});
$("topic").value = "sheet";
$("topic").onchange();
assert(!$("mode").hidden);
$("mode").value = "local";
$("text").value = "调整原理图";
await $("send").click();
last({action:"send",text:"调整原理图",model:"local",revision:"r2"});
ui.render(initial);
ui.render(guided);
assert.equal($("topic").value,"board");
const boardResume = {...boardState,board:{...board,checkpoint:boardPoint}};
ui.render(boardProject);
$("docs").click();
assert(find($("savedDrawings"),n=>n.textContent.includes("PCB")).length);
snapshot = boardResume;
await button("savedDrawings","核对断点").click();
last({action:"project_checkpoint",id:boardPoint.id,revision:"r2"});
assert($("library").hidden && !$("chat").hidden);
for (const detail of [boardPoint.sha256,boardPoint.next,boardPoint.completed,"3 / 8"]) {
  assert(find($("cards"),n=>String(n.textContent).includes(detail)).length);
}
assert(!button("cards","确认恢复并等待审核"));
await button("cards","确认恢复 PCB 并等待审核").click();
last({action:"export",approval:board.approval,revision:"board-2"});
for (const patch of [{approval:""},{image:null},{foreground:false},{checkpoint:{...boardPoint,sha256:""}}]) {
  ui.render({...boardResume,board:{...boardResume.board,...patch}});
  assert(!button("cards","确认恢复 PCB 并等待审核"));
  assert(!button("cards","在 EDA 分步绘制 PCB"));
  assert(!button("cards","确认后台写入 PCB 副本并导出"));
}
ui.render({...boardState,integrated:false});
assert(!button("cards","在 EDA 分步绘制 PCB"));
ui.render(boardState);
assert(button("cards","在 EDA 分步绘制 PCB"));
assert.equal(calls.length,0);

// Clicks are bound to task and checkpoint. Polls cannot confirm continuous mode.
ui.bind();
live = {task:"one",page:"page1",kind:"sch",index:0,total:3,seq:1,mode:"stage",label:"操作 A",allowed:["step","run","take"]};
ui.displayLive(live);
assert.equal(command("step").textContent,"绘制第一步");
await command("step").click();
last({client:"",page:"page1",task:"one",seq:1,command:"step"});
live = {...live,index:1,seq:2,completed:"操作 A",label:"操作 B"};
ui.displayLive(live);
assert.equal(command("step").textContent,"审核通过，下一步");
assert($("completed").textContent.includes("操作 A"));
assert($("liveLabel").textContent.includes("操作 B"));
await command("run").click();
assert(!$("confirmRun").hidden);
ui.displayLive({...live,task:"two"});
assert($("confirmRun").hidden);
assert.equal(calls.length,0);
await command("run").click();
ui.displayLive({...live,task:"two",seq:3});
assert($("confirmRun").hidden);
assert.equal(calls.length,0);
ui.displayLive(live);
await command("run").click();
$("cancelRun").click();
assert.equal(calls.length,0);
await command("run").click();
ui.displayLive({...live});
await $("acceptRun").click();
last({client:"",page:"page1",task:"one",seq:2,command:"run"});
ui.displayLive({...live,mode:"continuous",allowed:["pause"]});
assert(!command("pause").hidden && command("step").hidden);
ui.displayLive({...live,index:3,allowed:["finish"]});
assert(!command("finish").hidden && command("step").hidden);
assert.equal(calls.length,0);
// The localhost browser can examine previews but cannot start or drive a drawing.
const browser = new Script(source+"\n({render,run,watch})").runInNewContext({document,fetch,clearTimeout,setTimeout});
browser.render(plan);
assert(!button("cards","在 EDA 分步绘制"));
browser.render({...plan,integrated:false,foreground:false});
assert(!button("cards","确认后台新建独立 EDA 工程"));
browser.render(ready);
assert($("checkpoints").hidden && $("savedDrawings").hidden);
browser.render(inspection);
assert(!button("cards","确认恢复并等待审核"));
browser.render(boardState);
assert(!button("cards","在 EDA 分步绘制 PCB"));
browser.render(boardResume);
assert(!button("cards","确认恢复 PCB 并等待审核"));
await browser.run({action:"export",approval:board.approval});
await browser.run({action:"create",approval:inspection.approval});
await browser.watch();
assert.equal(calls.length,0);

// The assistant controls a separate drawing window. Drive the real event handlers,
// resolving responses out of order and interrupting a command after submission.
const timers = new Map(), sent = [];
const flush = async delay => {
  for (const [fn,ms] of [...timers]) if (ms === delay && timers.delete(fn)) fn();
  await settle();
};
let owner = 0, reply;
const control = new Script(source+"\n({watch,stopWatching})").runInNewContext({
  document,
  setTimeout(fn,ms) { timers.set(fn,ms); return fn; },
  clearTimeout(fn) { timers.delete(fn); },
  crypto:{getRandomValues(bytes){return bytes.fill(++owner);}},
  eda:{
    sys_ClientUrl:{request(url,method,data,{headers}) {
      assert.equal(headers["X-CopperPact-Client"],"eda");
      assert(url.endsWith("/live"));
      sent.push(JSON.parse(data));
      return reply();
    }}
  }
});
const ok = value => ({ok:true,json:async () => value});
const start = {...live,page:"tab-a",seq:7,completed:"已完成的步骤",elapsed_ms:2073};
reply = () => ok(start);
control.watch();
await settle();
assert.equal(sent.length,1);
assert.equal(sent[0].page,"");
assert.equal(sent[0].command,undefined);
assert.equal($("liveElapsed").textContent,"上步 2.1 秒");
let oldPoll,write;
reply = () => new Promise((resolve,reject) => { oldPoll = reject; });
await flush(250);
reply = () => new Promise(resolve => { write = resolve; });
const issued = command("step").click();
assert(command("step").disabled);
assert.equal($("liveMode").textContent,"正在发送指令");
await command("step").onclick();
await settle();
assert.equal(sent.filter(r=>r.command).length,1);
assert.equal(sent.at(-1).page,start.page);
write(ok({...start,seq:8,busy:true,allowed:["take"],elapsed_ms:31}));
await issued;
oldPoll(Error("expired read"));
await settle();
assert.equal($("liveMode").textContent,"本步后暂停");
assert($("liveRetry").hidden);
const next = {...start,index:2,seq:9,completed:"已更新",label:"最后一步"};
reply = () => ok(next);
await flush(250);
assert.equal($("liveCount").textContent,"2 / 3");
await command("run").click();
assert.equal(sent.filter(r=>r.command).length,1);
reply = () => ok({...next,mode:"continuous",seq:10,busy:true,allowed:["pause"]});
await $("acceptRun").click();
assert(!command("pause").hidden);
reply = () => ok({...next,mode:"continuous",pending:"run",renew:true,seq:11,busy:false,allowed:["pause"]});
await flush(250);
assert.equal(sent.at(-1).task,undefined);
reply = () => ok({...next,mode:"continuous",pending:"run",renew:false,seq:12,busy:true,allowed:["pause"]});
await flush(250);
assert.deepEqual(sent.at(-1),{client:sent[0].client,page:next.page,task:next.task,seq:11});
reply = () => ok({...next,seq:13,busy:true,allowed:["take"]});
await command("pause").click();
assert.deepEqual(sent.filter(r=>r.command).map(r=>r.command),["step","run","pause"]);
reply = () => ok({...next,seq:12});
await flush(250);
reply = () => ({ok:true,json:async () => { throw SyntaxError("empty body"); }});
await command("step").click();
assert(!$("liveRetry").hidden && $("liveButtons").hidden);
assert($("liveError").textContent.includes("响应不完整"));
const count = sent.length;
await flush(250);
assert.equal(sent.length,count);
reply = () => ok({...next,seq:13});
$("reconnect").click();
await settle();
assert.equal(sent.length,count+1);
assert(!sent.at(-1).command);
assert.notEqual(sent.at(-1).client,sent.at(-2).client);
// A stale response from a different drawing page must never change ownership.
reply = () => ok({...next,seq:14,page:"different"});
await command("step").click();
assert.equal(sent.at(-1).page,start.page);
assert.equal(sent.length,count+2);
assert(!$("liveRetry").hidden);
reply = () => ok({...next,seq:14});
$("reconnect").click();
await settle();
let finish;
reply = () => new Promise(resolve=>{finish=resolve;});
const timeOut = command("step").click();
await settle();
await flush(6000);
await timeOut;
assert(!$("liveRetry").hidden && $("liveButtons").hidden);
assert($("liveError").textContent.includes("超时"));
finish(ok({...next,seq:15}));
await settle();
assert($("liveButtons").hidden);
assert.equal(sent.length,count+4);
reply = () => ok({error:"图纸发生变化"});
$("reconnect").click();
await settle();
assert.equal($("liveMode").textContent,"绘制已停止");
assert.equal($("liveError").textContent,"图纸发生变化");
assert($("liveButtons").hidden);
await command("step").onclick();
assert.equal(sent.length,count+5);
control.stopWatching();

// The chat uses the same live task without a second concurrent /state poll.
timers.clear();
const requests = [];
let result = {...inspection,busy:"create"}, drawing = start, answer;
const sentChats = [], sentCommands = [];
const assistant = new Script(source+"\n({render,run})").runInNewContext({
  document, crypto:{getRandomValues(bytes){return bytes.fill(5);}},
  setTimeout(fn,ms) { timers.set(fn,ms); return fn; },
  clearTimeout(fn) { timers.delete(fn); },
  eda:{sys_ClientUrl:{request(url,method,data,{headers}) {
    const name = url.split("/").at(-1);
    requests.push(name);
    assert.equal(headers["X-CopperPact-Client"],"eda");
    if (name === "action") {
      assert.equal(JSON.parse(data).action,result.busy);
      return ok({accepted:true});
    }
    if (name === "state") return ok(result);
    if (name === "chat") {
      assert(url.endsWith("/live/chat"));
      sentChats.push(JSON.parse(data));
      return answer();
    }
    assert.equal(name,"live");
    if (JSON.parse(data).command) sentCommands.push(JSON.parse(data));
    return ok(drawing);
  }}}
});
assistant.render(inspection);
const busy = button("cards","确认恢复并等待审核").click();
await settle();
assert.deepEqual(requests,["action","state","live"]);
assert(!$("liveComposer").hidden && !$("chat").hidden && !$("liveText").disabled);
assert.equal($("liveKind").textContent,"原理图");
await flush(650);
await flush(250);
assert.equal(requests.filter(n=>n==="state").length,1);
drawing = {error:"已保留保存点"};
result = {...ready,stage:"failed",error:drawing.error};
await flush(250);
await flush(250);
await busy;
assert.equal(requests.filter(n=>n==="action").length,1);
assert.equal(requests.at(-1),"state");
assert.equal($("notice").textContent,drawing.error);
assert($("live").hidden && !$("checkpoints").hidden);

// PCB uses the same controls. Conversation remains available during continuous
// drawing. Responses, even command-like or markup text, never drive the canvas.
timers.clear();
requests.length = 0;
const history = [{role:"assistant",text:"上轮记录"}];
result = {...boardState,history,busy:"export"};
drawing = {...start,kind:"pcb",layout:"请手动并排",mode:"continuous",busy:true,
  allowed:["pause","take"],model_calls:1,answering:false,messages:[]};
assistant.render({...boardState,history});
const boardBusy = button("cards","在 EDA 分步绘制 PCB").click();
await settle();
assert.deepEqual(requests,["action","state","live"]);
assert.equal($("liveKind").textContent,"PCB");
assert.equal($("liveLayout").textContent,drawing.layout);
assert(!$("liveComposer").hidden && !$("chat").hidden && !$("liveText").disabled);
assert.equal($("messages").children.length,1);
assert.equal($("liveModel").value,"local");
const question = {role:"user",text:"请记下建议，不要重画"};
const response = {role:"assistant",text:"<button>连续绘制</button>"};
$("liveText").value = question.text;
let accepted;
answer = () => new Promise(resolve => { accepted = resolve; });
const questionSent = $("liveSend").click();
await settle();
await $("liveSend").onclick();
assert.deepEqual(sentChats,[{client:"05".repeat(16),page:drawing.page,task:drawing.task,seq:7,
  model:"local",text:question.text}]);
drawing = {...drawing,seq:8,messages:[question],answering:true};
accepted(ok(drawing));
await questionSent;
assert.equal($("liveText").value,"");
assert(!$("liveText").disabled && $("liveSend").disabled);
assert(!command("pause").disabled && !command("pause").hidden);
assert.equal(sentCommands.length,0);
$("liveText").value = "问题二";
drawing = {...drawing,seq:9,mode:"stage",busy:false,allowed:["run","step","undo","take"]};
await command("pause").click();
assert.deepEqual(sentCommands,[{client:"05".repeat(16),page:drawing.page,task:drawing.task,seq:8,command:"pause"}]);
// An asynchronous answer can arrive without a change in drawing sequence.
drawing = {...drawing,messages:[question,response],answering:false};
await flush(250);
assert.equal($("liveMessages").children.length,2);
assert(find($("liveMessages"),n=>n.textContent===response.text).length);
assert(!find($("liveMessages"),n=>n.tag==="button").length);
assert.equal($("liveText").value,"问题二");
assert(!$("liveSend").disabled);
$("liveModel").value = "codex";
$("liveModel").onchange();
assert($("livePrivacy").textContent.includes("进度"));
answer = () => ({ok:false,json:async () => ({error:"进度已经变化"})});
await $("liveSend").click();
assert.equal($("liveText").value,"问题二");
assert.equal(sentChats.at(-1).model,"codex");
assert($("liveChatError").textContent.includes("进度已经变化"));
await flush(250);
assert.equal(sentChats.length,2);
assert.equal(sentCommands.length,1);
assert.equal(requests.filter(n=>n==="state").length,1);
answer = () => ok(drawing = {...drawing,seq:10,model_calls:0,answering:true});
await $("liveSend").click();
assert.equal($("liveModel").value,"local");
assert($("liveModel").lastElementChild.disabled);
assert.equal(sentCommands.length,1);
drawing = {};
result = {...boardState,history:[...history,question,response]};
await flush(250);
await flush(650);
await flush(250);
await boardBusy;
assert($("live").hidden && $("liveComposer").hidden);
assert.equal($("messages").children.length,3);
assert.equal($("liveMessages").children.length,0);
assert.equal(requests.filter(n=>n==="action").length,1);
console.log("Project selection, knowledge, clarification, stage control, recovery and disconnection checks passed.");
