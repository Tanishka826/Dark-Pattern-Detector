// End-to-end check: REAL backend process + REAL unpacked extension in real headless Chrome.
// Usage: node extension/test/extension_analyze_check.mjs [screenshot.png]
// Needs Node 22+, Google Chrome, the project's .venv (or PYTHON=...), and port 8000 free (the manifest's host
// permission is fixed to http://127.0.0.1:8000/*).
// Not covered: the real toolbar click (the activeTab grant needs a human gesture). chrome.tabs.query and
// chrome.scripting.executeScript are stubbed to return the extractor's real output for the fixture page;
// everything else (popup code, extension origin, host-permission transport, backend, pipeline) is real.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os, { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const extDir = realpathSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), ".."));
const root = path.resolve(extDir, "..");
const CHROME = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PYTHON = process.env.PYTHON || path.join(root, ".venv/bin/python");
const screenshotPath = process.argv[2];
const MARKER = "E2E-PRIVATE-PAGE-TEXT-9c1d";
const BASE = "http://127.0.0.1:8000";

const portBusy = () => new Promise((r) => { const s = net.connect({ host: "127.0.0.1", port: 8000 }); s.on("connect", () => { s.destroy(); r(true); }); s.on("error", () => r(false)); });
if (await portBusy()) { console.error("port 8000 is already in use; stop whatever is listening there and retry"); process.exit(2); }

const fixture = JSON.parse(readFileSync(path.join(root, "backend/tests/fixtures/extraction_sample.json"), "utf8"));
const marked = structuredClone(fixture);
marked.elements.find((e) => e.id === "e4").label_text = `Add insurance ${MARKER}`;
marked.page.title = MARKER;
const oversized = structuredClone(fixture);
const filler = oversized.elements[0];
oversized.elements = Array.from({ length: 1000 }, (_, i) => ({ ...structuredClone(filler), id: `e${i + 1}`, parent_id: null, text: "x".repeat(1000) }));

const results = [];
const check = async (name, fn) => {
  try { await fn(); results.push(true); console.log(`  ok   ${name}`); }
  catch (e) { results.push(false); console.log(`  FAIL ${name}\n       ${String(e.message).split("\n").slice(0, 6).join("\n       ")}`); }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const freePort = () => new Promise((r) => { const s = net.createServer().listen(0, () => { const p = s.address().port; s.close(() => r(p)); }); });

let backend, backendLog = "";
async function startBackend() {
  backend = spawn(PYTHON, ["-B", "-m", "app.serve"], { cwd: root, env: { ...process.env, PYTHONPATH: path.join(root, "backend"), PYTHONDONTWRITEBYTECODE: "1", DPD_HOST: "127.0.0.1", DPD_PORT: "8000" }, stdio: ["ignore", "pipe", "pipe"] });
  backend.stdout.on("data", (d) => (backendLog += d)); backend.stderr.on("data", (d) => (backendLog += d));
  for (let i = 0; i < 100; i++) { try { if ((await fetch(`${BASE}/health`)).ok) return; } catch {} await sleep(150); }
  throw new Error("backend did not start:\n" + backendLog);
}
const stopBackend = async () => { if (backend) { backend.kill("SIGKILL"); backend = null; await sleep(400); } };

let fake;
const startFake = (mode) => new Promise((resolve) => {
  fake = http.createServer((req, res) => {
    req.resume();
    if (mode === "hang") return; // accept the request and never answer
    if (mode === "garbage") { res.writeHead(200, { "content-type": "application/json" }).end("this is not json"); return; }
    if (mode === "wrong-shape") { res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ hello: "world" })); return; }
    if (mode === "error500") { res.writeHead(500, { "content-type": "text/plain" }).end("boom"); return; }
  });
  fake.listen(8000, "127.0.0.1", resolve);
});
const stopFake = async () => { if (fake) { fake.closeAllConnections?.(); await new Promise((r) => fake.close(r)); fake = null; } };

const profile = mkdtempSync(path.join(tmpdir(), "dpd-e2e-"));
const chromePort = await freePort();
const chrome = spawn(CHROME, ["--headless=new", "--no-first-run", "--no-default-browser-check", `--remote-debugging-port=${chromePort}`, `--user-data-dir=${profile}`, "--enable-unsafe-extension-debugging", "--window-size=900,1100", "about:blank"], { stdio: "ignore" });

const connect = async (url) => {
  const ws = new WebSocket(url);
  await new Promise((r) => (ws.onopen = r));
  let n = 0; const pend = new Map(); const events = [];
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); } else events.push(d); };
  const send = (method, params = {}) => new Promise((r) => { const i = ++n; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  return { ws, send, events };
};

try {
  await startBackend();
  let page, ev, requests;
  let browser;
  const popupRequests = () => requests().filter((r) => r.url.startsWith(BASE));

  console.log("\nBackend process");
  await check("backend listens on 127.0.0.1 only (lsof), not on all interfaces", () => {
    let out = "";
    try { out = execFileSync("lsof", ["-nP", "-iTCP:8000", "-sTCP:LISTEN"], { encoding: "utf8" }); } catch { console.log("       (lsof unavailable; skipped)"); return; }
    assert.match(out, /127\.0\.0\.1:8000/); assert.doesNotMatch(out, /\*:8000|0\.0\.0\.0:8000|\[::\]:8000|\[::1\]:8000/);
  });
  await check("the machine's LAN address refuses connections on port 8000", async () => {
    const lan = Object.values(os.networkInterfaces()).flat().find((i) => i && i.family === "IPv4" && !i.internal);
    if (!lan) { console.log("       (no LAN interface; skipped)"); return; }
    const outcome = await new Promise((r) => { const s = net.connect({ host: lan.address, port: 8000, timeout: 2500 }); s.on("connect", () => { s.destroy(); r("connected"); }); s.on("timeout", () => { s.destroy(); r("timeout"); }); s.on("error", (e) => r(e.code)); });
    assert.notEqual(outcome, "connected", `reachable on ${lan.address}`);
  });
  const rawPost = (headers, body = JSON.stringify({ extraction: fixture })) => new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port: 8000, path: "/analyze", method: "POST", headers: { "content-type": "application/json", ...headers } }, (res) => { let t = ""; res.on("data", (d) => (t += d)); res.on("end", () => resolve({ status: res.statusCode, body: t })); });
    req.on("error", reject); req.end(body);
  });
  await check("real HTTP: foreign Host and web-page Origin headers are refused (403); valid local request works", async () => {
    assert.equal((await rawPost({ host: "evil.example" })).status, 403);
    assert.equal((await rawPost({ origin: "https://evil.example" })).status, 403);
    assert.equal((await rawPost({})).status, 200);
  });

  // ---- browser + extension
  let version;
  for (let i = 0; i < 60 && !version; i++) { try { version = await (await fetch(`http://127.0.0.1:${chromePort}/json/version`)).json(); } catch { await sleep(200); } }
  browser = await connect(version.webSocketDebuggerUrl);
  const loaded = await browser.send("Extensions.loadUnpacked", { path: extDir });
  const id = loaded.result?.id;
  console.log(`\nExtension in real Chrome ${version.Browser} (id ${id})`);
  await browser.send("Target.createTarget", { url: `chrome-extension://${id}/popup/popup.html` });
  await sleep(1500);
  const list = await (await fetch(`http://127.0.0.1:${chromePort}/json/list`)).json();
  const target = list.find((t) => t.url.startsWith(`chrome-extension://${id}/`));
  assert.ok(target, "popup target not found");
  page = await connect(target.webSocketDebuggerUrl);
  await page.send("Runtime.enable"); await page.send("Network.enable"); await page.send("Page.enable");
  ev = async (expression) => { const r = await page.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }); if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description); return r.result.result.value; };
  requests = () => page.events.filter((e) => e.method === "Network.requestWillBeSent").map((e) => ({ url: e.params.request.url, method: e.params.request.method }));
  const setPage = (extraction) => ev(`window.__EXTRACTION = ${JSON.stringify(extraction)}; chrome.tabs.query = async () => [{ id: 7 }];
    chrome.scripting.executeScript = async (o) => (o.files ? [{ result: null }] : [{ result: window.__EXTRACTION }]); 'stubbed'`);
  const click = async (id2, waitMs = 700) => { await ev(`document.getElementById('${id2}').click()`); await sleep(waitMs); };
  const dom = async () => JSON.parse(await ev(`JSON.stringify({
    status: document.getElementById('status').textContent, statusError: document.getElementById('status').classList.contains('error'),
    analysisHidden: document.getElementById('analysis').hidden, resultsHidden: document.getElementById('results').hidden,
    analyzeDisabled: document.getElementById('analyze').disabled, extractDisabled: document.getElementById('extract').disabled,
    headline: document.getElementById('analysis-headline').textContent, rules: [...document.querySelectorAll('#analysis-rules > li')].map(li => ({ status: li.dataset.status, text: li.textContent })),
    counts: document.getElementById('analysis-counts').textContent, warnings: document.getElementById('analysis-warnings').textContent,
    classifier: document.getElementById('analysis-classifier').textContent, notice: document.getElementById('analysis-notice').textContent,
    injected: document.querySelectorAll('#analysis img, #analysis script, #analysis b').length, bodyText: document.body.innerText })`));

  await check("permissions in the real extension: activeTab + scripting, host access only to the local backend", async () => {
    assert.deepEqual(await ev("chrome.permissions.getAll()"), { origins: ["http://127.0.0.1:8000/*"], permissions: ["activeTab", "scripting"] });
  });
  await check("the disclosure is visible before anything is sent and nothing has been requested yet", async () => {
    const d = await dom();
    assert.match(d.bodyText, /What Analyze page sends/); assert.match(d.bodyText, /this computer/); assert.match(d.bodyText, /does not store or log/);
    assert.deepEqual(popupRequests(), []);
  });
  console.log("\nExplicit-click behaviour");
  await setPage(marked);
  await check("'Extract signals only' stays local: no request is made to the backend", async () => {
    await click("extract");
    const d = await dom();
    assert.match(d.status, /^Done/); assert.equal(d.resultsHidden, false); assert.equal(d.analysisHidden, true);
    assert.deepEqual(popupRequests(), []);
  });
  console.log("\nAnalyze page against the real backend");
  await check("clicking Analyze page sends exactly one POST to http://127.0.0.1:8000/analyze and renders the report", async () => {
    await click("analyze", 1500);
    const sent = popupRequests();
    assert.deepEqual(sent, [{ url: `${BASE}/analyze`, method: "POST" }]);
    const d = await dom();
    assert.match(d.status, /^Analysis complete/); assert.equal(d.statusError, false); assert.equal(d.analysisHidden, false);
    assert.equal(d.headline, "0 of 5 checks reached a conclusion; 5 were inconclusive.");
    assert.equal(d.rules.length, 5); assert.ok(d.rules.every((r) => r.status === "insufficient_signals" && r.text.includes("insufficient_signals")));
    assert.match(d.counts, /triggered: 0/); assert.match(d.counts, /insufficient_signals: 5/);
    assert.equal(d.analyzeDisabled, false); assert.equal(d.extractDisabled, false);
  });
  await check("element ids and missing-signal reasons are shown (BS-001 points at e2, e6, e8, e14)", async () => {
    const d = await dom();
    const bs1 = d.rules.find((r) => r.text.startsWith("BS-001")).text;
    for (const eid of ["e2", "e6", "e8", "e14"]) assert.match(bs1, new RegExp(`element ${eid}\\b`));
    assert.match(bs1, /cost_amount_or_is_commitment/); assert.match(bs1, /Missing information/); assert.match(bs1, /Why/);
    assert.match(d.rules.find((r) => r.text.startsWith("BS-002")).text, /does not extract this signal/);
    assert.match(d.rules.find((r) => r.text.startsWith("II-001")).text, /needs_designation/);
  });
  await check("insufficient evidence is never presented as clean, safe, compliant or a violation", async () => {
    const d = await dom();
    const authored = d.rules.map((r) => r.text).join(" ") + d.classifier;
    assert.doesNotMatch(authored, /\b(clean|safe|compliant|violat\w*|illegal|unlawful|passed)\b/i);
    assert.match(d.rules[0].text, /neither a finding nor evidence about the page either way/);
    assert.equal(d.classifier, "Text classifier: off. Only rule-based checks are shown.");
    assert.match(d.notice, /does not mean the page is safe, compliant/); assert.equal(d.injected, 0);
  });
  await check("the service's logs contain no page text and no per-request lines", () => {
    assert.ok(!backendLog.includes(MARKER), "page text was logged");
    assert.doesNotMatch(backendLog, /POST \/analyze|"POST/);
    assert.ok(backendLog.split("\n").filter(Boolean).length <= 6, backendLog);
  });
  if (screenshotPath) {
    const shot = await page.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    writeFileSync(screenshotPath, Buffer.from(shot.result.data, "base64")); console.log(`       screenshot -> ${screenshotPath}`);
  }

  console.log("\nSize limits over real HTTP from the extension origin");
  const padded = (size) => { const raw = JSON.stringify({ extraction: fixture }); return raw + " ".repeat(size - Buffer.byteLength(raw)); }; // bytes, not characters (the fixture contains multi-byte characters)
  const post = (body, type = "application/json") => ev(`fetch('${BASE}/analyze', { method: 'POST', headers: { 'Content-Type': '${type}' }, body: ${JSON.stringify(body)} }).then(async r => ({ status: r.status, body: (await r.text()).slice(0, 200) }))`);
  await check("exactly 1 MiB is accepted; one byte more is rejected with 413", async () => {
    assert.equal((await post(padded(1048576))).status, 200);
    const big = await post(padded(1048577));
    assert.equal(big.status, 413); assert.match(big.body, /payload_too_large/);
  });
  await check("invalid JSON -> 400, wrong media type -> 415, bad schema -> 422 (no page text echoed)", async () => {
    assert.equal((await post("{broken")).status, 400);
    assert.equal((await post(JSON.stringify({ extraction: fixture }), "text/plain")).status, 415);
    const bad = structuredClone(fixture); bad.schema_version = "9.9.9"; bad.elements[0].text = MARKER;
    const r = await post(JSON.stringify({ extraction: bad }));
    assert.equal(r.status, 422); assert.ok(!r.body.includes(MARKER));
  });
  await check("a page whose signals exceed 1 MiB is refused by the popup before anything is sent", async () => {
    await setPage(oversized);
    const before = popupRequests().length;
    await click("analyze", 900);
    const d = await dom();
    assert.match(d.status, /larger than the 1 MiB limit/); assert.equal(d.statusError, true); assert.equal(d.analysisHidden, true);
    assert.equal(popupRequests().length, before);
    assert.equal(d.analyzeDisabled, false);
  });
  await setPage(marked);

  console.log("\nFailure modes");
  await stopBackend();
  await check("backend not running -> clear message, nothing rendered, buttons usable again", async () => {
    await click("analyze", 1200);
    const d = await dom();
    assert.match(d.status, /Could not reach the local analysis service at http:\/\/127\.0\.0\.1:8000/); assert.match(d.status, /python -m app\.serve/);
    assert.equal(d.statusError, true); assert.equal(d.analysisHidden, true); assert.equal(d.analyzeDisabled, false);
  });
  for (const [mode, expected, label] of [
    ["garbage", /not a valid analysis report/, "a response that is not JSON"],
    ["wrong-shape", /not a valid analysis report/, "a JSON response of the wrong shape"],
    ["error500", /internal error \(HTTP 500\)/, "an HTTP 500"],
  ]) {
    await startFake(mode);
    await check(`${label} -> clear error, report not displayed`, async () => {
      await click("analyze", 1200);
      const d = await dom();
      assert.match(d.status, expected); assert.equal(d.statusError, true); assert.equal(d.analysisHidden, true); assert.equal(d.analyzeDisabled, false);
    });
    await stopFake();
  }
  await startFake("hang");
  await check("a service that never answers -> timeout message after 10 s, UI recovers", async () => {
    const t0 = Date.now();
    await ev(`document.getElementById('analyze').click()`);
    let d;
    for (let i = 0; i < 40; i++) { await sleep(500); d = await dom(); if (!d.analyzeDisabled) break; }
    const elapsed = Date.now() - t0;
    assert.match(d.status, /did not answer in time/); assert.equal(d.statusError, true); assert.equal(d.analyzeDisabled, false);
    assert.ok(elapsed >= 9000 && elapsed < 14000, `timed out after ${elapsed} ms`);
  });
  await stopFake();
  await check("the service can be started again and Analyze works without reopening anything", async () => {
    await startBackend();
    await click("analyze", 1500);
    const d = await dom();
    assert.match(d.status, /^Analysis complete/); assert.equal(d.analysisHidden, false);
  });
  page.ws.close(); browser.ws.close();
} finally {
  await stopFake().catch(() => {});
  await stopBackend();
  chrome.kill("SIGKILL");
  await sleep(300);
  rmSync(profile, { recursive: true, force: true });
}
const failed = results.filter((ok) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed || !results.length ? 1 : 0);
