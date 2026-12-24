// Exercise the shipped form with a minimal DOM. No paired client, server or EDA.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Script} from "node:vm";

const html = await readFile(new URL("../copperpact/assistant.html", import.meta.url), "utf8");
const script = html.split("<script>")[1].split("</script>")[0];
new Script(script, {filename: "assistant.html"});
const nodes = [], calls = [], notice = {};
function element(tag) {
  const node = {
    tag, children: [], value: "", checked: false,
    append(child) { this.children.push(child); },
    focus() { this.focused = true; },
    click() { this.clicked = true; this.onclick?.(); }
  };
  nodes.push(node);
  return node;
}
const render = new Script(
  script.slice(script.indexOf("function el("), script.indexOf("function expand(")) +
  script.slice(script.indexOf("function actionButton("), script.indexOf("function review(")) +
  "\nboardReview"
).runInNewContext({
  document: {createElement: element}, plugin:true, expand() {}, $: () => notice,
  run: data => calls.push(JSON.parse(JSON.stringify(data)))
});
function show(state) {
  nodes.length = 0;
  render(element("body"), state);
  assert.equal(calls.length, 0);
  return nodes.filter(n => n.tag === "button");
}

assert.equal(show({eda: false}).length, 2);
const buttons = show({eda: true});
assert.equal(buttons.length, 4);
buttons[0].click();
const fields = nodes.filter(n => n.tag === "input");
assert(fields[0].focused);
assert.equal(calls.length, 0);
["37.8", "26.9", "1.6", "1.431", "0.25", "0.275", "0.210", "0.125",
  "125", "0.050", "", "0.7", "0.3", "0.14", "0.2"].forEach((v,i) => fields[i].value = v);
buttons[0].click();
const offline = calls.pop();
assert.equal(offline.native, false);
assert.deepEqual(offline.profile.board, [0, 0, 37800, 26900]);
assert.equal(offline.profile.rules.gap, 1431);
assert.equal(offline.profile.rules.bridge, null);
fields[10].checked = true;
fields[10].onchange();
buttons[1].click();
const request = calls.pop();
assert.equal(request.native, true);
assert.deepEqual(request.profile.rules.bridge, {diameter: 700, drill: 300, ring: 140, clearance: 200});
buttons[3].click();
const picker = fields.at(-1);
assert(picker.clicked);
picker.files = [{size: 500, text: async () => JSON.stringify(request.profile)}];
await picker.onchange();
assert.deepEqual(calls.pop(), request);

const layout = show({eda:true, preview:{parts:[{ref:"F7",pins:["rail","rail",null]}]}});
const controls = nodes.filter(n => n.tag==="select");
const inputs = nodes.filter(n => n.tag==="input");
assert.equal(inputs.length,fields.length+1);
fields.slice(0,10).forEach((f,i)=>inputs[i].value=f.value);
controls[0].value = "Bottom";
controls[1].value = "auto";
inputs.at(-2).value = "0.35";
layout[1].click();
assert.equal(calls.length,0);
layout[0].click();
const rotated = calls.pop();
assert.deepEqual(rotated.profile.placement,{F7:{side:"Bottom",rotations:[0,90,180,270]}});
assert.deepEqual(rotated.profile.rules.widths,{rail:350});
inputs.at(-2).value = "0.05";
layout[0].click();
assert.equal(calls.length,0);

const board = {native: true, image: "<svg/>", cam_check: {parts: 3, placements: 2, holes: 1},
  rules: request.profile.rules, placements: [["Q4", 5600, 6700, "Top", 270]],
  silk: [["Q4", 5600, 6700, 3900, 7850, 42, 7]], board_sha256: "a".repeat(64), approval: "synthetic"};
const preview = show({eda: true, board});
assert.equal(preview.length, 5);
assert(preview.at(-1).textContent.includes("后台"));
const has = text => nodes.some(n => n.textContent?.includes?.(text));
assert(has("顶面 · 270°"));
assert(has("锚点 3900, 7850 µm"));
assert(has("字号 42 mil · 线宽 7 mil"));
preview.at(-1).click();
assert.deepEqual(calls.pop(), {action: "export", approval: "synthetic"});
assert.equal(show({eda:true,integrated:true,board}).length,4);
assert.equal(show({eda:false,board}).length,2);
const staged = show({eda:true,integrated:true,board:{...board,foreground:true,steps:["导入网络","绘制轮廓"]}});
assert(has("PCB 绘制清单 · 2 步"));
assert(has("导入网络"));
assert.equal(staged.length,5);
assert(staged.at(-1).textContent.includes("分步绘制 PCB"));
assert(has("锚点 3900, 7850 µm"));
staged.at(-1).click();
assert.deepEqual(calls.pop(),{action:"export",approval:"synthetic"});
const saved = {...board, image: null, package: "test.zip", mode: "offline", native: false, sha256: "b".repeat(64)};
const done = show({eda: true, board: saved});
assert.equal(done.length, 4);
assert(!has("绿油"));
const native = {...saved, mode: "eda", native: true, pcb: {drc_errors: 0, ratlines: 0},
                layers: {mask_match: false, mask_differences: [{}]}};
const ready = show({eda: true, board: native});
assert.equal(ready.length, 5);
assert(has("native/layers.json"));
assert(has("1.6 mm") && has("120 µm") && has("绿油") && has("机械铣边"));
ready.at(-1).click();
assert.deepEqual(calls.pop(), {action: "process", process: "jlc-green-1oz"});
const fabrication = {
  status: "rejected", release_allowed: false, failed: ["silk_line"], mask_exact: false, mask_within_limits: true,
  checks: {silk_line: {measured: 140, limit: 150, bound: "min", passed: false, objects: ["GTO"]},
           area_ratio: {measured: 0.775, limit: 0.66, bound: "min", passed: true, objects: ["Q4.2"]},
           mask_delta: {measured: 0.8, limit: 1, bound: "max", passed: true, objects: ["GTS Q4.2"]}},
  assembly: {consistent: true, complete: false, unverified: [{ref:"Q4"}]},
  pending: ["assembly_reference", "stencil_approval"]
};
show({eda:true, board:{...native, fabrication}});
assert(has("有差异") && has("满足") && has("未通过 · 丝印线宽"));
assert(has("0.8 µm · 要求 ≤ 1 µm") && has("0.775 · 要求 ≥ 0.66"));
assert(has("装配复核未完成 · Q4") && has("独立装配基准") && has("钢网确认"));
console.log("Board form, mode, placement, silk preview, confirmation and read-only process review passed.");
