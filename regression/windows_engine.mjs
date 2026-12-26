// Exercise the shipped wizard logic with a stub SDK and a real WebCrypto verifier.
import assert from "node:assert/strict";
import {createHmac, webcrypto, randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

const html = readFileSync(0,"utf8");
const js = html.slice(html.indexOf("const local = "),html.indexOf("async function api("));
const payload = readFileSync(process.argv[2]);
const key = randomBytes(24).toString("base64url");
const file = "Z:/Fixture/Test Account/AppData/Local/CopperPact/session.json";
let bad, read = 0, state = 0, online = 0, offline = 0;
const elements = {};
const $ = id => elements[id] ||= {};
const source = () => new Blob([bad === "truncated" ? payload.subarray(1) : payload]);
const eda = {
  sys_FileSystem:{
    async readFileFromFileSystem(path) {
      ++read;
      assert.equal(path,file);
      if (bad === "permission") return undefined;
      return new Blob([JSON.stringify({key,version:release.version})]);
    },
    async getExtensionFile(path) {
      ++offline;
      assert.equal(path,"engine/CopperPact-Setup-"+release.version+"-win-x64.exe");
      return source();
    }
  },
  sys_ClientUrl:{
    async request(url,method,body,opts) {
      assert.equal(method,"GET");
      assert.equal(body,undefined);
      if (url.startsWith("https:")) {
        ++online;
        assert.equal(opts,undefined);
        assert.equal(url,"https://github.com/Twillpower/CopperPact/releases/download/v"+release.version+
                         "/CopperPact-Setup-"+release.version+"-win-x64.exe");
        return new Response(source(),{status:bad==="missing"?404:200});
      }
      assert.equal(opts.headers.Authorization,undefined);
      assert.equal(opts.headers["X-CopperPact-Client"],"eda");
      const nonce = url.split("/").at(-1);
      assert.match(nonce,/^[a-f0-9]{64}$/);
      const proof = createHmac("sha256",key).update("CopperPact/"+release.version+"/"+nonce).digest("hex");
      return Response.json({file:bad==="path"?"D:/../AppData/Local/CopperPact/session.json":file,
        proof:bad==="spoof"?"0".repeat(64):proof,version:bad==="version"?"0.0.1":release.version});
    }
  }
};
const ctx = {eda, $, crypto:webcrypto, Blob, TextEncoder, atob, setTimeout, clearTimeout,
             locked:false,watching:false,key:"",run(...args){assert.equal(args.length,0); ++state;}};
const {release,discover,detectEngine,prepareInstaller,offerInstaller} = runInNewContext(
  js+"\n({release,discover,detectEngine,prepareInstaller,offerInstaller})",ctx);
assert.equal((await prepareInstaller()).blob.size,payload.length);
assert.equal(online,Number(!release.offline));
assert.equal(offline,Number(release.offline));
bad="truncated";
await assert.rejects(prepareInstaller(),/损坏/);
if (!release.offline) {
  bad="missing";
  await assert.rejects(prepareInstaller(),/下载/);
}
bad="";
await offerInstaller();
assert.equal($("installer").disabled,false);
assert.equal($("installer").textContent,"保存引擎 "+release.version);
release.signature = "AAAA"+release.signature.slice(4);
await assert.rejects(prepareInstaller(),/签名/);
for (bad of ["path","version"]) await assert.rejects(discover());
assert.equal(read,0);
for (bad of ["permission","spoof"]) await assert.rejects(discover());
assert.equal(ctx.key,"");
bad="";
await detectEngine(1);
assert.equal(ctx.key,key);
assert.equal(state,1);
console.log(release.offline?"Offline":"Online","installer verification and automatic pairing passed.");
