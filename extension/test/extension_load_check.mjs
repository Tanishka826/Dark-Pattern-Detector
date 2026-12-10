// Dev verification: loads the unpacked extension into real headless Chrome and checks what Chrome accepted.
// Usage: node extension/test/extension_load_check.mjs     (Node 22+, Google Chrome 126+)
// Not covered: the real toolbar click. activeTab is only granted by that user gesture, so the success path of
// chrome.scripting.executeScript cannot be driven from here; the refusal path is checked instead.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, realpathSync, rmSync } from "node:fs";
import net from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const extDir = realpathSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), ".."));
const CHROME = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const port = await new Promise((r) => { const s = net.createServer().listen(0, () => { const p = s.address().port; s.close(() => r(p)); }); });
const profile = mkdtempSync(path.join(tmpdir(), "dpd-load-"));
const chrome = spawn(CHROME, [
  "--headless=new", "--no-first-run", "--no-default-browser-check", `--remote-debugging-port=${port}`,
  `--user-data-dir=${profile}`, "--enable-unsafe-extension-debugging", "about:blank",
], { stdio: "ignore" });

const results = [];
const check = async (name, fn) => {
  try { await fn(); results.push(true); console.log(`  ok   ${name}`); }
  catch (e) { results.push(false); console.log(`  FAIL ${name}\n       ${String(e.message).split("\n").join("\n       ")}`); }
};
const connect = async (url) => {
  const ws = new WebSocket(url);
  await new Promise((r) => (ws.onopen = r));
  let n = 0; const pend = new Map(); const events = [];
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); } else events.push(d); };
  const send = (method, params = {}) => new Promise((r) => { const i = ++n; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  return { ws, send, events };
};

try {
  let version;
  for (let i = 0; i < 50 && !version; i++) {
    try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); } catch { await new Promise((r) => setTimeout(r, 200)); }
  }
  const browser = await connect(version.webSocketDebuggerUrl);
  const loaded = await browser.send("Extensions.loadUnpacked", { path: extDir });
  console.log("\nUnpacked extension in real Chrome " + version.Browser);
  let id;
  await check("Chrome accepts and loads the extension", () => { id = loaded.result?.id; assert.match(id ?? "", /^[a-p]{32}$/, JSON.stringify(loaded)); });
  await browser.send("Target.createTarget", { url: `chrome-extension://${id}/popup/popup.html` });
  await new Promise((r) => setTimeout(r, 1500));
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const target = list.find((t) => t.url.startsWith(`chrome-extension://${id}/`));
  await check("popup page opens under the chrome-extension:// origin", () => { assert.ok(target); assert.equal(target.title, "Dark Pattern Detector"); });
  const page = await connect(target.webSocketDebuggerUrl);
  await page.send("Runtime.enable"); await page.send("Log.enable");
  const ev = async (expression) => (await page.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.result.value;

  await check("granted permissions are exactly activeTab + scripting, plus only the local backend as host permission", async () => {
    assert.deepEqual(await ev("chrome.permissions.getAll()"), { origins: ["http://127.0.0.1:8000/*"], permissions: ["activeTab", "scripting"] });
    const m = await ev("chrome.runtime.getManifest()");
    assert.equal(m.manifest_version, 3);
    assert.deepEqual(m.host_permissions, ["http://127.0.0.1:8000/*"]);
    for (const k of ["content_scripts", "background", "optional_permissions", "optional_host_permissions", "content_security_policy", "externally_connectable"]) assert.equal(m[k], undefined, k);
  });
  await check("sensitive APIs are not available to the extension", async () => {
    const t = await ev("({ cookies: typeof chrome.cookies, history: typeof chrome.history, webRequest: typeof chrome.webRequest, downloads: typeof chrome.downloads, storage: typeof chrome.storage })");
    assert.deepEqual(t, { cookies: "undefined", history: "undefined", webRequest: "undefined", downloads: "undefined", storage: "undefined" });
  });
  await check("popup script runs under the extension CSP and its click handler reaches the real API", async () => {
    const r = JSON.parse(await ev(`(async () => { document.getElementById('extract').click(); await new Promise(r => setTimeout(r, 600));
      return JSON.stringify({ status: document.getElementById('status').textContent, error: document.getElementById('status').classList.contains('error'), hidden: document.getElementById('results').hidden }); })()`));
    // No toolbar gesture here, so activeTab is not granted and Chrome must refuse. The popup must fail gracefully.
    assert.match(r.status, /Could not read this page/); assert.equal(r.error, true); assert.equal(r.hidden, true);
    const problems = page.events.filter((e) => e.method === "Runtime.exceptionThrown" || (e.method === "Log.entryAdded" && e.params.entry.level === "error"));
    assert.deepEqual(problems.map((p) => p.params.entry?.text || p.params.exceptionDetails?.text), []);
  });
  page.ws.close(); browser.ws.close();
} finally {
  chrome.kill("SIGKILL");
  await new Promise((r) => setTimeout(r, 300));
  rmSync(profile, { recursive: true, force: true });
}
const failed = results.filter((ok) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed || !results.length ? 1 : 0);
