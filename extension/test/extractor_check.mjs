// Dev verification: runs the extractor and popup in real headless Chrome via the DevTools protocol.
// Usage: node extension/test/extractor_check.mjs [screenshot.png]
// Set DPD_DUMP_EXTRACTION=path.json to also save the extractor's real output for the fixture page.
// Needs Node 22+ and Google Chrome. This is a manual check, not part of the pytest suite.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const extDir = path.resolve(here, "..");
const CHROME = process.env.CHROME_PATH || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const screenshotPath = process.argv[2];
const extractorSource = readFileSync(path.join(extDir, "content/extractor.js"), "utf8");

const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json" };
const requestLog = [];
const server = http.createServer((req, res) => {
  requestLog.push(req.url);
  const file = path.join(extDir, decodeURIComponent(new URL(req.url, "http://x").pathname));
  if (!file.startsWith(extDir)) { res.writeHead(403).end(); return; }
  try {
    const body = readFileSync(file);
    res.writeHead(200, { "content-type": types[path.extname(file)] || "application/octet-stream" }).end(body);
  } catch { res.writeHead(404).end(); }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const origin = `http://127.0.0.1:${server.address().port}`;

const freePort = await new Promise((r) => { const s = net.createServer().listen(0, () => { const p = s.address().port; s.close(() => r(p)); }); });
const profile = mkdtempSync(path.join(tmpdir(), "dpd-chrome-"));
const chrome = spawn(CHROME, [
  "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-gpu",
  `--remote-debugging-port=${freePort}`, `--user-data-dir=${profile}`, "--window-size=1000,900", "about:blank",
], { stdio: "ignore" });

async function cleanup() {
  chrome.kill("SIGKILL");
  server.close();
  await new Promise((r) => setTimeout(r, 300));
  rmSync(profile, { recursive: true, force: true });
}

let results = [];
async function check(name, fn) {
  try { await fn(); results.push([name, true]); console.log(`  ok   ${name}`); }
  catch (e) { results.push([name, false]); console.log(`  FAIL ${name}\n       ${String(e.message).split("\n").join("\n       ")}`); }
}

try {
  let targets;
  for (let i = 0; i < 50; i++) {
    try { targets = await (await fetch(`http://127.0.0.1:${freePort}/json/list`)).json(); if (targets.length) break; } catch {}
    await new Promise((r) => setTimeout(r, 200));
  }
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  let id = 0; const pending = new Map(); const listeners = [];
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) { const { ok, bad } = pending.get(msg.id); pending.delete(msg.id); msg.error ? bad(new Error(msg.error.message)) : ok(msg.result); }
    else listeners.forEach((l) => l(msg));
  };
  const send = (method, params = {}) => new Promise((ok, bad) => { const i = ++id; pending.set(i, { ok, bad }); ws.send(JSON.stringify({ id: i, method, params })); });
  const evalJS = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  };
  const navigate = async (url) => {
    const loaded = new Promise((r) => { const l = (m) => { if (m.method === "Page.loadEventFired") { listeners.splice(listeners.indexOf(l), 1); r(); } }; listeners.push(l); });
    await send("Page.navigate", { url }); await loaded;
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  const networkSeen = [];
  listeners.push((m) => { if (m.method === "Network.requestWillBeSent") networkSeen.push(m.params.request.url); });
  const extract = async () => JSON.parse(await evalJS("JSON.stringify(globalThis.__dpdExtract())"));

  // ---------------------------------------------------------------- fixture page
  console.log("\nExtractor on fixture page");
  await navigate(`${origin}/test/fixtures/sample_checkout.html?session=SECRET-QUERY-TOKEN&u=1#frag-secret`);
  await evalJS(extractorSource);
  await new Promise((r) => setTimeout(r, 800)); // let browser-initiated loads (favicon) settle
  await evalJS(`window.__netCalls = []; (() => {
    const note = (n) => window.__netCalls.push(n);
    const f = window.fetch; window.fetch = (...a) => { note('fetch'); return f(...a); };
    const o = XMLHttpRequest.prototype.open; XMLHttpRequest.prototype.open = function (...a) { note('xhr'); return o.apply(this, a); };
    navigator.sendBeacon = () => { note('sendBeacon'); return false; };
    const W = window.WebSocket; window.WebSocket = function (...a) { note('websocket'); return new W(...a); };
    window.EventSource = function () { note('eventsource'); };
  })()`);
  const netBefore = networkSeen.length;
  const out = await extract();
  if (process.env.DPD_DUMP_EXTRACTION) {
    // Used to refresh backend/tests/fixtures/extraction_sample.json (real extractor output for the fixture page).
    const portless = { ...out, page: { ...out.page, url: out.page.url.replace(origin, "http://127.0.0.1:0") } };
    writeFileSync(process.env.DPD_DUMP_EXTRACTION, JSON.stringify(portless, null, 2) + "\n");
  }
  await new Promise((r) => setTimeout(r, 300));
  const pageNetCalls = await evalJS("window.__netCalls");
  const netDuring = networkSeen.slice(netBefore).filter((u) => !u.endsWith("/favicon.ico"));
  const by = (pred) => out.elements.find(pred);
  const text = (t) => out.elements.filter((e) => e.text === t || e.label_text === t);
  const wcag = (hex1, hex2) => {
    const lum = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)).reduce((a, c, i) => a + c * [0.2126, 0.7152, 0.0722][i], 0);
    const [a, b] = [lum(hex1), lum(hex2)]; return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  };

  await check("schema, limits and page info", () => {
    assert.equal(out.schema_version, "0.1.0");
    assert.equal(out.limits.maxElements, 300);
    assert.equal(out.page.url, `${origin}/test/fixtures/sample_checkout.html`); // query string and fragment dropped
    assert.ok(!JSON.stringify(out).includes("SECRET-QUERY-TOKEN") && !JSON.stringify(out).includes("frag-secret"));
    assert.equal(out.page.frame, "top");
    assert.match(out.page.title, /Synthetic checkout/);
    assert.ok(out.notices.length >= 3);
  });
  await check("no network requests during extraction (API calls and protocol-level requests)", () => {
    assert.deepEqual(pageNetCalls, []); // fetch / XHR / sendBeacon / WebSocket / EventSource never invoked
    assert.deepEqual(netDuring, []); // only Chrome's own favicon fetch is exempt
  });
  await check("output shape matches the backend's real-extractor fixture (contract drift guard)", () => {
    const fixture = JSON.parse(readFileSync(path.join(extDir, "..", "backend/tests/fixtures/extraction_sample.json"), "utf8"));
    const keys = (objs) => [...new Set(objs.flatMap((o) => Object.keys(o)))].sort();
    const shape = (o) => ({
      top: Object.keys(o).sort(), page: Object.keys(o.page).sort(), stats: Object.keys(o.stats).sort(),
      excluded: Object.keys(o.stats.excluded).sort(), limits: Object.keys(o.limits).sort(),
      element: keys(o.elements), state: keys(o.elements.map((e) => e.state)),
      style: keys(o.elements.map((e) => e.style)), rect: keys(o.elements.map((e) => e.rect)),
    });
    assert.deepEqual(shape(out), shape(fixture), "regenerate backend/tests/fixtures/extraction_sample.json (see README)");
    assert.equal(out.schema_version, fixture.schema_version);
  });
  await check("ids are unique, sequential in document order, parent ids resolve", () => {
    const ids = out.elements.map((e) => e.id);
    assert.deepEqual(ids, ids.map((_, i) => `e${i + 1}`));
    for (const e of out.elements) if (e.parent_id) assert.ok(ids.includes(e.parent_id), e.parent_id);
  });
  await check("invisible elements excluded", () => {
    for (const t of ["Hidden by display", "Hidden by visibility", "Off canvas", "Opacity zero", "Hidden attribute"]) assert.equal(by((e) => e.text === t), undefined, t);
    assert.ok(out.stats.excluded.not_visible >= 5);
  });
  await check("navigation and footer boilerplate excluded", () => {
    for (const t of ["Home", "Deals", "Menu", "Privacy", "Footer button"]) assert.equal(by((e) => e.text === t), undefined, t);
    assert.ok(out.stats.excluded.boilerplate >= 5);
  });
  await check("form-field values are never read or returned", () => {
    const blob = JSON.stringify(out);
    for (const secret of ["SECRET-PERSONAL-VALUE-123", "hunter2", "someone@example.com"]) assert.ok(!blob.includes(secret), secret);
    assert.equal(by((e) => e.tag === "input" && ["text", "password", "email"].includes(e.type)), undefined);
  });
  await check("repeated identical buttons are capped", () => {
    assert.equal(out.elements.filter((e) => e.text === "Add to cart").length, 3);
    assert.ok(out.stats.excluded.repeated >= 2);
  });
  await check("pre-checked checkbox: checked + preselected + label + control name", () => {
    const e = by((x) => x.control_name === "gift_wrap");
    assert.equal(e.kind, "checkbox"); assert.equal(e.state.checked, true); assert.equal(e.state.preselected, true);
    assert.equal(e.state.changed_since_load, false); assert.match(e.label_text, /gift wrap/i); assert.match(e.label_text, /49/);
  });
  await check("unchecked checkbox: checked=false, preselected=false", () => {
    const e = by((x) => x.control_name === "insurance");
    assert.equal(e.state.checked, false); assert.equal(e.state.preselected, false);
  });
  await check("native checkbox/radio draw no text, so contrast is not reported for them", () => {
    for (const e of out.elements.filter((x) => (x.kind === "checkbox" || x.kind === "radio") && x.tag === "input" && x.style_measured_on === "element")) assert.equal(e.style.contrast_ratio, null, e.id);
  });
  await check("visually hidden native checkbox is kept via its label", () => {
    const e = by((x) => x.control_name === "donate");
    assert.ok(e, "donate checkbox missing");
    assert.equal(e.style_measured_on, "associated_label"); assert.equal(e.state.preselected, true);
    assert.ok(e.rect.width > 1 && e.rect.height > 1);
  });
  await check("radios: group checked state", () => {
    const std = by((x) => x.kind === "radio" && /Standard/.test(x.label_text)), exp = by((x) => x.kind === "radio" && /Express/.test(x.label_text));
    assert.equal(std.state.checked, true); assert.equal(exp.state.checked, false); assert.equal(std.control_name, "ship");
  });
  await check("ARIA checkbox: explicit role, checked, no preselected claim", () => {
    const e = by((x) => x.role_source === "explicit" && x.kind === "checkbox");
    assert.equal(e.role, "checkbox"); assert.equal(e.state.checked, true); assert.equal(e.state.preselected, null);
  });
  await check("dialog detected; its buttons are nested with parent_id and greater depth", () => {
    const d = by((x) => x.kind === "dialog");
    assert.equal(d.role, "dialog"); assert.equal(d.role_source, "explicit");
    for (const t of ["Yes, subscribe me", "No thanks"]) { const b = by((x) => x.text === t); assert.equal(b.parent_id, d.id, t); assert.ok(b.depth > d.depth, t); }
  });
  await check("promotional banner detected as banner by class hint", () => {
    const b = by((x) => x.kind === "banner" && /Sale ends/.test(x.text));
    assert.ok(b); assert.match(b.detected_by, /^hint:/);
  });
  await check("style signals: weight, size, contrast match an independent WCAG calculation", () => {
    const buy = by((x) => x.text === "Place order"), skip = by((x) => x.text.startsWith("No thanks, I don't"));
    assert.equal(buy.style.font_weight, 700); assert.equal(skip.style.font_weight, 400);
    assert.equal(buy.style.font_size_px, 18); assert.equal(skip.style.font_size_px, 11);
    assert.equal(buy.rect.width, 220); assert.equal(buy.rect.height, 48);
    assert.ok(Math.abs(buy.style.contrast_ratio - wcag("#ffffff", "#00aa66")) < 0.02, `${buy.style.contrast_ratio}`);
    assert.equal(buy.style.background_source, "self");
    assert.ok(Math.abs(skip.style.contrast_ratio - wcag("#aaaaaa", "#ffffff")) < 0.02, `${skip.style.contrast_ratio}`);
    assert.equal(skip.style.background_source, "ancestor"); // transparent button over the white body
  });
  await check("translucent ancestor is composited; gradient background reports unknown contrast", () => {
    const tr = by((x) => x.text === "On translucent"), g = by((x) => x.text === "On gradient");
    assert.ok(Math.abs(tr.style.contrast_ratio - wcag("#ffffff", "#808080")) < 0.15, `${tr.style.contrast_ratio}`);
    assert.equal(g.style.contrast_ratio, null); assert.equal(g.style.background_source, "background_image");
  });
  await check("links: same-origin flag, no query/fragment retained", () => {
    assert.equal(by((x) => x.text === "External terms").same_origin_link, false);
    assert.equal(by((x) => x.text === "Same-origin link").same_origin_link, true);
    assert.ok(!JSON.stringify(out).includes("token=abc"));
  });
  await check("text is bounded and truncation is flagged", () => {
    const e = by((x) => x.text.startsWith("LONGTEXT_START"));
    assert.ok(e.text.length <= 200); assert.equal(e.text_truncated, true); assert.ok(e.text_length > 1000);
    assert.ok(out.elements.every((x) => x.text.length <= 200));
  });
  await check("icon-only button falls back to aria-label", () => assert.ok(by((x) => x.aria_label === "Close icon button")));
  await check("hostile page text is returned as inert data", () => {
    assert.ok(by((x) => x.text === "<img src=x onerror=alert(1)> <script>alert(2)</script>"));
  });
  await check("repeatable: same page twice gives identical signals", async () => {
    const strip = (o) => ({ ...o, extracted_at: 0, stats: { ...o.stats, duration_ms: 0 } });
    assert.deepEqual(strip(await extract()), strip(out));
  });
  await check("double injection is harmless", async () => { await evalJS(extractorSource); await evalJS(extractorSource); assert.equal((await extract()).elements.length, out.elements.length); });

  // ---------------------------------------------------------------- limits
  console.log("\nLimits");
  await navigate("about:blank");
  await evalJS(extractorSource);
  await check("element cap keeps high-priority kinds and reports truncation", async () => {
    await evalJS(`document.body.innerHTML = Array.from({length: 500}, (_, i) => '<button>Btn ' + i + '</button>').join('') + '<label><input type="checkbox" checked> Last option</label>'`);
    const r = await extract();
    assert.equal(r.elements.length, 300); assert.equal(r.stats.truncated, true); assert.equal(r.stats.excluded.over_limit, 202); // 501 buttons... 500 buttons + 1 label + 1 checkbox = 502 candidates, 300 kept
    assert.ok(r.elements.some((e) => e.kind === "checkbox"), "checkbox (higher priority) was dropped");
    assert.deepEqual(r.elements.map((e) => e.id), r.elements.map((_, i) => `e${i + 1}`));
  });
  await check("scan cap stops very large pages", async () => {
    await evalJS(`document.body.innerHTML = Array.from({length: 6000}, (_, i) => '<a href="/p' + i + '">Link ' + i + '</a>').join('')`);
    const r = await extract();
    assert.equal(r.stats.stopped_by, "max_scanned"); assert.equal(r.stats.candidates_scanned, 5000); assert.ok(r.elements.length <= 300);
  });
  await check("empty page returns a well-formed empty result", async () => {
    await evalJS(`document.body.innerHTML = ''`);
    const r = await extract(); assert.equal(r.elements.length, 0); assert.equal(r.stats.truncated, false);
  });

  // ---------------------------------------------------------------- popup UI (stubbed chrome APIs)
  console.log("\nPopup UI (chrome.* APIs stubbed; real toolbar click not exercised)");
  const stubScript = (mode) => `
    window.chrome = { tabs: { query: async () => [{ id: 7 }] }, scripting: { executeScript: async (o) => {
      if (${JSON.stringify(mode)} === 'throw') throw new Error('Cannot access contents of url "chrome://extensions"');
      if (o.files) return [{ result: null }];
      return [{ result: ${JSON.stringify(mode === "empty" ? null : mode === "fixture" ? out : null)} }];
    } } };`;
  const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: stubScript("fixture") });
  const popupNetStart = networkSeen.length;
  await navigate(`${origin}/popup/popup.html`);
  await check("popup renders summary, preview and JSON from a result", async () => {
    await evalJS(`document.getElementById('extract').click()`);
    await new Promise((r) => setTimeout(r, 500));
    const dom = await evalJS(`JSON.stringify({ hidden: document.getElementById('results').hidden, status: document.getElementById('status').textContent,
      rows: [...document.querySelectorAll('#counts tbody tr')].map(r => r.textContent), previewCount: document.querySelectorAll('#preview li').length,
      previewText: document.getElementById('preview').textContent, imgs: document.querySelectorAll('#preview img, #preview script').length,
      title: document.getElementById('page-title').textContent, jsonLen: document.getElementById('json').value.length, facts: document.getElementById('facts').textContent })`);
    const d = JSON.parse(dom);
    assert.equal(d.hidden, false); assert.match(d.status, /^Done/); assert.ok(d.rows.some((r) => r.startsWith("checkbox")));
    assert.equal(d.previewCount, Math.min(50, out.elements.length)); assert.equal(d.imgs, 0);
    assert.ok(out.elements.length <= 50 && d.previewText.includes("<img src=x onerror=alert(1)> <script>alert(2)</script>"), "hostile text should be displayed literally");
    assert.match(d.title, /<b>bold<\/b>/); // title shown as literal text, not parsed as HTML
    assert.ok(d.jsonLen > 1000); assert.match(d.facts, /not visible/);
  });
  await check("hostile text is rendered as literal text (no injected elements anywhere)", async () => {
    const r = JSON.parse(await evalJS(`JSON.stringify({ bad: document.querySelectorAll('img, script:not([src])').length, boldTags: document.querySelectorAll('b').length })`));
    assert.equal(r.bad, 0); assert.equal(r.boldTags, 0);
  });
  if (screenshotPath) {
    const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    writeFileSync(screenshotPath, Buffer.from(shot.data, "base64"));
    console.log(`       screenshot -> ${screenshotPath}`);
  }
  await check("popup makes no network requests beyond its own files", () => {
    const own = networkSeen.slice(popupNetStart).filter((u) => !u.startsWith(origin) && !u.startsWith("data:") && !u.startsWith("about:"));
    assert.deepEqual(own, []);
  });
  await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
  for (const [mode, expect] of [["throw", /Could not read this page/], ["empty", /no usable data/]]) {
    const { identifier: id2 } = await send("Page.addScriptToEvaluateOnNewDocument", { source: stubScript(mode) });
    await navigate(`${origin}/popup/popup.html`);
    await check(`popup handles ${mode === "throw" ? "an inaccessible page (executeScript throws)" : "an empty result"}`, async () => {
      await evalJS(`document.getElementById('extract').click()`);
      await new Promise((r) => setTimeout(r, 300));
      const r = JSON.parse(await evalJS(`JSON.stringify({ status: document.getElementById('status').textContent, isError: document.getElementById('status').classList.contains('error'), hidden: document.getElementById('results').hidden, disabled: document.getElementById('extract').disabled })`));
      assert.match(r.status, expect); assert.equal(r.isError, true); assert.equal(r.hidden, true); assert.equal(r.disabled, false);
    });
    await send("Page.removeScriptToEvaluateOnNewDocument", { identifier: id2 });
  }
  ws.close();
} finally {
  await cleanup();
}
const failed = results.filter(([, ok]) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
