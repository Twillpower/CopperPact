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
  document: {createElement: element}, expand() {}, $: () => notice,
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

const board = {native: true, image: "<svg/>", cam_check: {parts: 3, placements: 2, holes: 1},
  rules: request.profile.rules, placements: [], board_sha256: "a".repeat(64), approval: "synthetic"};
const preview = show({eda: true, board});
assert.equal(preview.length, 5);
preview.at(-1).click();
assert.deepEqual(calls.pop(), {action: "export", approval: "synthetic"});
const done = show({eda: true, board: {...board, image: null, package: "test.zip",
  sha256: "b".repeat(64), layers: {mask_match: false, mask_differences: [{}]}}});
assert.equal(done.length, 4);
assert(nodes.some(n => n.textContent?.includes?.("native/layers.json")));
console.log("Board form, units, mode, confirmation and mask warning passed.");
