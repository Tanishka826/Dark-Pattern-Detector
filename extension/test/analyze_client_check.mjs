// Node-only unit checks for the popup's network client and view model (no browser needed).
// Usage: node extension/test/analyze_client_check.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { buildAnalysisView, describeError, isAnalysisReport, RULE_FIELD } from "../popup/analysis_view.js";
import { ANALYZE_URL, AnalyzeError, analyzeExtraction, MAX_REQUEST_BYTES, TIMEOUT_MS } from "../popup/analyze_client.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const fixture = (name) => JSON.parse(readFileSync(path.join(here, "../../backend/tests/fixtures", name), "utf8"));
const none = fixture("analysis_report_none.json");
const partial = fixture("analysis_report_partial.json");
const extraction = fixture("extraction_sample.json");

let passed = 0, failed = 0;
async function check(name, fn) {
  try { await fn(); passed++; console.log(`  ok   ${name}`); }
  catch (e) { failed++; console.log(`  FAIL ${name}\n       ${String(e.stack || e.message).split("\n").slice(0, 4).join("\n       ")}`); }
}
const json = (status, body) => ({ ok: status >= 200 && status < 300, status, text: async () => (typeof body === "string" ? body : JSON.stringify(body)) });
const spy = (impl) => { const calls = []; const f = async (url, init) => { calls.push({ url, init }); return impl(url, init); }; f.calls = calls; return f; };
const kindOf = async (p) => { try { await p; } catch (e) { assert.ok(e instanceof AnalyzeError, String(e)); return e; } throw new Error("expected rejection"); };
const hangUntilAbort = (url, init) => new Promise((_, reject) => init.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" }))));

console.log("\nanalyze_client");
await check("request: POST to the one local URL with safe fetch options and the exact body", async () => {
  const f = spy(() => json(200, none));
  const report = await analyzeExtraction(extraction, { fetchImpl: f });
  assert.deepEqual(report, none);
  assert.equal(f.calls.length, 1);
  const { url, init } = f.calls[0];
  assert.equal(url, "http://127.0.0.1:8000/analyze"); assert.equal(url, ANALYZE_URL);
  assert.equal(init.method, "POST"); assert.deepEqual(init.headers, { "Content-Type": "application/json" });
  assert.equal(init.credentials, "omit"); assert.equal(init.cache, "no-store"); assert.equal(init.referrerPolicy, "no-referrer");
  assert.ok(init.signal instanceof AbortSignal);
  assert.deepEqual(JSON.parse(init.body), { extraction });
  assert.deepEqual(Object.keys(JSON.parse(init.body)), ["extraction"]); // nothing else is attached
});
await check("accepts the real backend reports (contract with Python)", () => {
  assert.ok(isAnalysisReport(none) && isAnalysisReport(partial));
});
await check("backend not running -> backend_unreachable, with the start command in the user message", async () => {
  const e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => { throw new TypeError("Failed to fetch"); } }));
  assert.equal(e.kind, "backend_unreachable");
  const msg = describeError(e);
  assert.match(msg, /127\.0\.0\.1:8000/); assert.match(msg, /nothing was sent/); assert.match(msg, /python -m app\.serve/);
});
await check("no answer -> timeout (fetch hangs until aborted)", async () => {
  const t0 = Date.now();
  const e = await kindOf(analyzeExtraction(extraction, { fetchImpl: hangUntilAbort, timeoutMs: 60 }));
  assert.equal(e.kind, "timeout"); assert.ok(Date.now() - t0 < 2000);
  assert.match(describeError(e), /did not answer in time/);
});
await check("timeout also applies while the body is being read", async () => {
  const e = await kindOf(analyzeExtraction(extraction, { timeoutMs: 60, fetchImpl: async (u, init) => ({ ok: true, status: 200, text: () => hangUntilAbort(u, init) }) }));
  assert.equal(e.kind, "timeout");
});
await check("default timeout is 10 s", () => assert.equal(TIMEOUT_MS, 10000));
await check("HTTP errors keep status and the service's error code; message is bounded", async () => {
  let e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => json(413, { error: { code: "payload_too_large", message: "x".repeat(1000) } }) }));
  assert.deepEqual([e.kind, e.status, e.code], ["http_error", 413, "payload_too_large"]); assert.ok(e.message.length <= 300);
  assert.match(describeError(e), /1 MiB/);
  e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => json(422, { error: { code: "invalid_extraction", message: "schema_version: unsupported" } }) }));
  assert.match(describeError(e), /HTTP 422, invalid_extraction.*schema_version/);
  e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => json(500, "<html>Internal Server Error</html>") }));
  assert.deepEqual([e.kind, e.status, e.code], ["http_error", 500, null]); assert.match(describeError(e), /internal error \(HTTP 500\)/);
  e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => json(403, { error: { code: "forbidden", message: "nope" } }) }));
  assert.match(describeError(e), /HTTP 403, forbidden/);
});
await check("invalid responses are rejected, never displayed", async () => {
  for (const body of ["not json", "{}", "[]", "null", JSON.stringify({ ...none, classifier_enabled: true }),
                      JSON.stringify({ ...none, rules: { ...none.rules, total: 99 } }),
                      JSON.stringify({ ...none, rules: { ...none.rules, per_rule: none.rules.per_rule.map((r) => ({ ...r, status: "clean" })) } }),
                      JSON.stringify({ ...none, findings: "x" })]) {
    const e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => json(200, body) }));
    assert.equal(e.kind, "invalid_response", body.slice(0, 40));
    assert.match(describeError(e), /not a valid analysis report/);
  }
});
await check("response body unreadable -> invalid_response", async () => {
  const e = await kindOf(analyzeExtraction(extraction, { fetchImpl: async () => ({ ok: true, status: 200, text: async () => { throw new Error("boom"); } }) }));
  assert.equal(e.kind, "invalid_response");
});
await check("oversized payload is refused before any request (byte length, not character length)", async () => {
  const f = spy(() => json(200, none));
  const big = { p: "é".repeat(MAX_REQUEST_BYTES / 2) }; // 2 bytes each -> over the limit once wrapped
  const e = await kindOf(analyzeExtraction(big, { fetchImpl: f }));
  assert.equal(e.kind, "payload_too_large"); assert.equal(f.calls.length, 0);
  assert.match(describeError(e), /1 MiB/);
});
await check("limit boundary: exactly 1 MiB is sent, one byte more is not", async () => {
  const overhead = new TextEncoder().encode(JSON.stringify({ extraction: { p: "" } })).length;
  const exact = { p: "a".repeat(MAX_REQUEST_BYTES - overhead) };
  const f = spy(() => json(200, none));
  await analyzeExtraction(exact, { fetchImpl: f });
  assert.equal(f.calls.length, 1); assert.equal(new TextEncoder().encode(f.calls[0].init.body).length, MAX_REQUEST_BYTES);
  const f2 = spy(() => json(200, none));
  const e = await kindOf(analyzeExtraction({ p: exact.p + "a" }, { fetchImpl: f2 }));
  assert.equal(e.kind, "payload_too_large"); assert.equal(f2.calls.length, 0);
});

console.log("\nanalysis_view");
await check("rejects tampered or incomplete reports", () => {
  const clone = () => structuredClone(none);
  for (const mutate of [(r) => delete r.rules, (r) => (r.rules.per_rule[0].status = "clean"), (r) => (r.classifier_enabled = true),
                        (r) => delete r.interpretation_notice, (r) => (r.fields = null), (r) => (r.coverage_warnings = [1]),
                        (r) => (r.findings = [{ finding: {}, element_ids: [] }]), (r) => (r.source.element_count = "30"), (r) => delete r.source]) {
    const r = clone(); mutate(r); assert.equal(isAnalysisReport(r), false);
  }
  assert.equal(isAnalysisReport(null), false); assert.equal(isAnalysisReport("x"), false);
  assert.throws(() => buildAnalysisView({}), TypeError);
});
await check("all-inconclusive report: every rule is insufficient_signals, with reasons and element ids, never 'clean'", () => {
  const v = buildAnalysisView(none);
  assert.equal(v.headline, "0 of 5 checks reached a conclusion; 5 were inconclusive.");
  assert.deepEqual(v.counts, { triggered: 0, not_triggered: 0, insufficient_signals: 5 });
  assert.equal(v.rules.length, 5);
  for (const r of v.rules) {
    assert.equal(r.status, "insufficient_signals"); assert.equal(r.label, "insufficient_signals"); assert.equal(r.tone, "unknown");
    assert.match(r.gloss, /Inconclusive/); assert.match(r.gloss, /neither a finding/);
    assert.ok(r.fieldNote && r.fieldNote.field === RULE_FIELD[r.id] && r.fieldNote.reason.length > 10, r.id);
    assert.deepEqual(r.evidence, []);
  }
  const bs1 = v.rules.find((r) => r.id === "BS-001");
  assert.deepEqual(bs1.missing.map((m) => m.refersTo), ["e2", "e6", "e8", "e14"]);
  assert.match(bs1.missing[0].path, /^options\[\d+\]\./);
  assert.match(v.rules.find((r) => r.id === "BS-002").fieldNote.reason, /does not extract/);
  assert.match(v.notice, /does not mean the page is safe, compliant/); // the server's notice is shown verbatim
  assert.equal(v.classifierNote, "Text classifier: off. Only rule-based checks are shown.");
});
await check("triggered rule shows evidence with the preserved element ids; others stay inconclusive", () => {
  const v = buildAnalysisView(partial);
  assert.equal(v.headline, "1 of 5 checks reached a conclusion; 4 were inconclusive.");
  assert.deepEqual(v.counts, { triggered: 1, not_triggered: 0, insufficient_signals: 4 });
  const ii = v.rules.find((r) => r.id === "II-001");
  assert.equal(ii.status, "triggered"); assert.equal(ii.tone, "signal"); assert.match(ii.gloss, /not a legal finding/);
  assert.equal(ii.evidence.length, 1); assert.deepEqual(ii.evidence[0].elementIds, ["e29", "e30"]);
  assert.match(ii.evidence[0].description, /less prominent/); assert.equal(ii.fieldNote, null);
  assert.equal(v.rules.filter((r) => r.status === "insufficient_signals").length, 4);
});
await check("not_triggered is worded as 'no signal found', not as a guarantee", () => {
  const r = structuredClone(partial);
  r.rules.per_rule[0].status = "not_triggered"; r.rules.assessed = 2; r.rules.not_triggered = 1; r.rules.inconclusive = 3;
  const rule = buildAnalysisView(r).rules[0];
  assert.equal(rule.status, "not_triggered"); assert.equal(rule.tone, "none");
  assert.match(rule.gloss, /no signal was found/); assert.match(rule.gloss, /not a guarantee/);
});
await check("locally authored wording never claims a clean page, compliance, a violation or illegality", () => {
  const banned = /\b(clean|safe|safely|compliant|compliance|passed|passes|violat\w*|illegal|unlawful|guilty|fine|ok)\b/i;
  const authored = (v) => [v.headline, v.classifierNote, ...v.rules.flatMap((r) => [r.label, r.gloss, r.fieldNote?.field ?? ""])];
  for (const report of [none, partial]) for (const s of authored(buildAnalysisView(report))) assert.doesNotMatch(s, banned, s);
  for (const kind of ["backend_unreachable", "timeout", "payload_too_large", "invalid_response", "http_error", "other"]) {
    for (const s of [describeError({ kind, status: 422, code: "x", message: "m" }), describeError({ kind, status: 500 })]) assert.doesNotMatch(s, banned, s);
  }
});

console.log(`\n${passed}/${passed + failed} checks passed`);
process.exit(failed ? 1 : 0);
