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
    classList:{toggle(){}},
    append(child) { this.children.push(child); },
    replaceChildren(...nodes) { this.children = nodes; },
    get firstElementChild() { return this.children[0]; },
    get lastElementChild() { return this.children.at(-1); },
    querySelectorAll(t) { return this.children.filter(n => n.tag === t); },
    setAttribute(k,v) { this[k] = v; },
    closest() { return null; },
    focus() { this.focused = true; },
    scrollIntoView() { this.scrolled = true; },
    click() { assert(!this.disabled && !this.hidden); return this.onclick(); }
  };
}
for (const [,tag,attrs,id] of html.matchAll(/<(\w+)([^<>]*?\bid="([^"]+)"[^<>]*)>/g)) {
  ids.set(id,Object.assign(element(tag),{id,hidden:attrs.includes("hidden")}));
}
$("mode").append(element("option"));
for (const [,command] of html.matchAll(/<button data-command="([^"]+)"/g)) {
  const b = element("button");
  b.dataset.command = command;
  $("liveButtons").append(b);
}
const document = {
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
  return {ok:true,json:async () => endpoint === "state" ? snapshot : endpoint === "live" ? live : {}};
}
const context = {document, fetch};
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
ui.render({...plan,integrated:false});
assert(button("cards","确认后台新建独立 EDA 工程"));
ui.render({...plan,eda:false});
assert(!button("cards","在 EDA 分步绘制"));

// Clicks are bound to task and checkpoint. Polls cannot confirm continuous mode.
ui.bind();
live = {task:"one",index:0,total:3,seq:1,mode:"stage",label:"操作 A",allowed:["step","run","take"]};
ui.displayLive(live);
assert.equal(command("step").textContent,"绘制第一步");
await command("step").click();
last({client:"",page:"",task:"one",seq:1,command:"step"});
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
last({client:"",page:"",task:"one",seq:2,command:"run"});
ui.displayLive({...live,mode:"continuous",allowed:["pause"]});
assert(!command("pause").hidden && command("step").hidden);
ui.displayLive({...live,index:3,allowed:["finish"]});
assert(!command("finish").hidden && command("step").hidden);
assert.equal(calls.length,0);
console.log("Project selection, editable knowledge, clarification, schematic review and stage controls passed.");
