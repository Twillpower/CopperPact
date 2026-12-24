// Run the packaged menu adapter against a stub SDK. No desktop or network.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {Script} from "node:vm";

const source = await readFile(new URL("../extension/index.js", import.meta.url), "utf8");
const calls = [];
let exists = false;
let size = { width: 1350, height: 690 };
const eda = {
  sys_Window: { getViewportSize: () => size },
  sys_IFrame: {
    isIFrameAlreadyExist: async () => exists,
    async openIFrame(...args) { calls.push(["open", ...args]); exists = true; return true; },
    async showIFrame(id) { calls.push(["show", id]); return true; },
    async modifyIFrame(id, rect) { calls.push(["modify", id, {...rect}]); return true; }
  }
};
const context = {eda};
new Script(source).runInNewContext(context);
const {openAssistant} = context.edaEsbuildExportName;
assert.deepEqual(await Promise.all([openAssistant(), openAssistant()]), [true, true]);
const id = "copperpact-assistant";
assert.equal(calls.length, 1);
assert.deepEqual(calls[0].slice(0, 5), ["open", "/iframe/index.html", 400, 618, id]);
const {x, y, maximizeButton, grayscaleMask} = calls[0][5];
assert.deepEqual([x, y, maximizeButton, grayscaleMask], [8, 8, false, false]);
size = { width: 352, height: 580 };
await openAssistant();
assert.deepEqual(calls.slice(1), [
  ["show", id], ["modify", id, {x: 8, y: 8, width: 320, height: 508}]
]);
delete eda.sys_IFrame.modifyIFrame;
await openAssistant();
assert.deepEqual(calls.at(-1), ["show", id]);
assert.equal(calls.filter(call => call[0] === "open").length, 1);
console.log("Assistant menu and window geometry passed");
