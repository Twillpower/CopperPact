// Optional real CSS layout test. No paired engine, editor, model or browser profile.
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {dirname, join, resolve} from "node:path";
import {pathToFileURL} from "node:url";
import {setTimeout as delay} from "node:timers/promises";

assert(process.argv[2],"Pass a headless Chromium executable path.");
const browser = resolve(process.argv[2]);
const source = readFileSync(new URL("../copperpact/assistant.html", import.meta.url),"utf8");
const widths = [[320,508],[400,590],[400,400],[320,400]];
const fixture = source.replace("<script>", `<script>
const eda = {sys_ClientUrl:{request(){throw Error("unexpected network request");}}};
</script><script>`).replace("</html>",`
<script>
const view = {task:"local",page:"mock",seq:3,kind:"pcb",layout:"请将插件和独立绘图窗口并排后审核。",
  target:"long name ".repeat(20),total:36,index:2,label:"绘制连接线 "+"BUS".repeat(12),completed:"放置器件",
  model_calls:2,messages:[{role:"user",text:"上一步做了什么？"},{role:"assistant",text:"已放置器件。"}]};
watch = () => {};
openDrawing({busy:"export",history:[]});
const measures = [];
for (const running of [false,true]) {
  displayLive({...view,busy:running,mode:running?"continuous":"stage",
    allowed:running?["pause","take","undo"]:["step","run","undo","take"]});
  $("liveModel").value = running ? "codex" : "local";
  livePrivacy();
  const visible = node => {
    const r = node.getBoundingClientRect();
    return r.width>0 && r.height>0 && r.left>=0 && r.top>=0 && r.bottom<=innerHeight && r.right<=innerWidth;
  };
  const control = document.querySelector(running?'[data-command=pause]':'[data-command=step]');
  measures.push({width:innerWidth,height:innerHeight,running,chat:$("feed").clientHeight,
    visible:[control,$("liveText"),$("liveSend"),$("liveLabel"),$("livePrivacy")].every(visible),
    overflow:[document.documentElement,$("feed"),$("live"),$("liveComposer")].some(n=>n.scrollWidth>n.clientWidth),
    clipped:$("live").scrollHeight>$("live").clientHeight});
}
parent.record(measures);
</script></html>`);
const safe = fixture.replaceAll("&","&amp;").replaceAll('"',"&quot;");
const html = `<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src 'self'">
<pre id="result"></pre><script>
const data=[];
function record(values){
  data.push(...values);
  document.getElementById("result").textContent=JSON.stringify(data);
  if(data.length===${widths.length*2}) console.warn("LAYOUT:"+JSON.stringify(data));
}
</script>`+widths.map(([w,h])=>`<iframe width="${w}" height="${h}" srcdoc="${safe}"></iframe>`).join("");
const base = resolve(tmpdir());
const dir = mkdtempSync(join(base,"copperpact-layout-"));
try {
  const file = join(dir,"layout.html");
  writeFileSync(file,html);
  const logfile = join(dir,"layout.log");
  const result = spawnSync(browser,["--headless=new","--dump-dom","--no-first-run","--disable-gpu",
    "--enable-logging=file","--log-file="+logfile,
    "--no-default-browser-check","--disable-sync","--disable-extensions","--disable-default-apps",
    "--disable-background-networking","--disable-component-update","--host-resolver-rules=MAP * ~NOTFOUND",
    "--proxy-server=http://127.0.0.1:9","--user-data-dir="+join(dir,"profile"),pathToFileURL(file).href],
    {encoding:"utf8",maxBuffer:4000000,timeout:30000,windowsHide:true});
  if (result.error) throw result.error;
  assert.equal(result.status,0,result.stderr.slice(0,400));
  // Some Windows launchers don't forward the headless child's stdout.
  let measurements = result.stdout.match(/<pre id="result">([^<]+)<\/pre>/)?.[1];
  for (let i=0;i<50 && !measurements;i++) {
    await delay(100);
    if (existsSync(logfile)) measurements = readFileSync(logfile,"utf8").match(/LAYOUT:(\[.*\])/ )?.[1];
  }
  assert(measurements,"Browser did not return layout measurements.");
  const rows = JSON.parse(measurements);
  console.table(rows);
  assert.equal(rows.length,widths.length*2);
  for (const [w,h] of widths) {
    const viewport = rows.filter(r=>r.width===w && r.height===h);
    assert.equal(viewport.length,2);
    for (const row of viewport) assert(row.chat>=72 && row.visible && !row.overflow && !row.clipped);
  }
} finally {
  assert.equal(dirname(dir),base);
  await delay(500);
  rmSync(dir,{recursive:true,maxRetries:5,retryDelay:200});
}
