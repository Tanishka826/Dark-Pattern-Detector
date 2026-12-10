import { AnalyzeError, analyzeExtraction } from "./analyze_client.js";
import { buildAnalysisView, describeError } from "./analysis_view.js";
import { describeElement, isExtractionResult, KIND_ORDER, summarize } from "./summarize.js";

const PREVIEW_LIMIT = 50;
const $ = (id) => document.getElementById(id);

function setStatus(message, isError = false) {
  const el = $("status");
  el.textContent = message;
  el.classList.toggle("error", isError);
}

// Page text is untrusted: everything below is written with textContent, never innerHTML.
function render(result) {
  const s = summarize(result);
  $("page-title").textContent = result.page.title || "(untitled page)";
  $("page-url").textContent = result.page.url;

  const tbody = $("counts").tBodies[0];
  tbody.replaceChildren();
  for (const kind of [...KIND_ORDER, ...Object.keys(s.counts).filter((k) => !KIND_ORDER.includes(k))]) {
    if (!s.counts[kind]) continue;
    const tr = tbody.insertRow();
    tr.insertCell().textContent = kind;
    tr.insertCell().textContent = String(s.counts[kind]);
  }

  $("facts").replaceChildren(...s.facts.map((f) => Object.assign(document.createElement("li"), { textContent: f })));

  const list = $("preview");
  list.replaceChildren();
  for (const el of result.elements.slice(0, PREVIEW_LIMIT)) {
    const d = describeElement(el);
    const li = document.createElement("li");
    const head = document.createElement("div");
    head.className = "row-head";
    const kind = document.createElement("span");
    kind.className = "kind";
    kind.textContent = `${d.id} ${d.kind}`;
    const text = document.createElement("span");
    text.className = "text";
    text.textContent = d.text;
    head.append(kind, text);
    const chips = document.createElement("div");
    chips.className = "chips";
    for (const c of d.chips) {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = c;
      chips.append(chip);
    }
    li.append(head, chips);
    list.append(li);
  }
  $("preview-note").textContent =
    result.elements.length > PREVIEW_LIMIT ? `(first ${PREVIEW_LIMIT} of ${result.elements.length})` : "";

  $("json").value = JSON.stringify(result, null, 2);
  $("results").hidden = false;
}

async function readPage() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || tab.id === undefined) throw new Error("No active tab found.");
  await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content/extractor.js"] });
  const [injection] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: () => globalThis.__dpdExtract(),
  });
  const result = injection?.result;
  if (!isExtractionResult(result)) throw new Error("The page returned no usable data.");
  return result;
}

const unreadable = (err) =>
  `Could not read this page. Browser-internal pages, the Chrome Web Store and some PDFs are not allowed. (${err.message})`;

function setBusy(busy) {
  $("extract").disabled = busy;
  $("analyze").disabled = busy;
}

async function extract() {
  setBusy(true);
  $("results").hidden = true;
  $("analysis").hidden = true;
  setStatus("Extracting...");
  try {
    const result = await readPage();
    render(result);
    setStatus(`Done. Signals extracted at ${new Date(result.extracted_at).toLocaleTimeString()}.`);
  } catch (err) {
    setStatus(unreadable(err), true);
  } finally {
    setBusy(false);
  }
}

const li = (text, className) => Object.assign(document.createElement("li"), { textContent: text, className: className ?? "" });
const p = (text, className) => Object.assign(document.createElement("p"), { textContent: text, className: className ?? "" });

// Everything below comes from the service's JSON about an untrusted page: textContent only, never innerHTML.
function renderAnalysis(report) {
  const view = buildAnalysisView(report);
  $("analysis-headline").textContent = view.headline;
  $("analysis-source").textContent = `${view.source.url} (${view.source.elements} elements extracted)`;
  $("analysis-counts").replaceChildren(
    li(`triggered: ${view.counts.triggered}`),
    li(`not_triggered: ${view.counts.not_triggered}`),
    li(`insufficient_signals: ${view.counts.insufficient_signals}`),
  );

  const list = $("analysis-rules");
  list.replaceChildren();
  for (const r of view.rules) {
    const item = document.createElement("li");
    item.className = `rule tone-${r.tone}`;
    item.dataset.status = r.status;
    const head = document.createElement("div");
    head.className = "rule-head";
    head.append(
      Object.assign(document.createElement("span"), { className: "rule-title", textContent: `${r.id} \u00b7 ${r.title}` }),
      Object.assign(document.createElement("span"), { className: "status", textContent: r.label }),
    );
    item.append(head, p(r.gloss, "gloss"));

    if (r.evidence.length) {
      item.append(p("Evidence", "detail-label"));
      const ul = document.createElement("ul");
      ul.className = "detail";
      for (const ev of r.evidence) {
        ul.append(li(ev.elementIds.length ? `${ev.description} [elements: ${ev.elementIds.join(", ")}]` : ev.description));
      }
      item.append(ul);
    }
    if (r.missing.length) {
      item.append(p("Missing information", "detail-label"));
      const ul = document.createElement("ul");
      ul.className = "detail";
      for (const m of r.missing) ul.append(li(m.refersTo ? `${m.path} (element ${m.refersTo})` : m.path));
      item.append(ul);
    }
    if (r.fieldNote) {
      item.append(p("Why", "detail-label"), p(`${r.fieldNote.field}: ${r.fieldNote.status}. ${r.fieldNote.reason}`, "detail"));
    }
    list.append(item);
  }

  $("analysis-warnings").replaceChildren(...view.warnings.map((w) => li(w)));
  $("analysis-classifier").textContent = view.classifierNote;
  $("analysis-notice").textContent = view.notice;
  $("analysis-json").value = JSON.stringify(report, null, 2);
  $("analysis").hidden = false;
}

// Sends data only here, and only because the user clicked "Analyze page".
async function analyze() {
  setBusy(true);
  $("results").hidden = true;
  $("analysis").hidden = true;
  setStatus("Reading this page...");
  let extraction;
  try {
    extraction = await readPage();
  } catch (err) {
    setStatus(unreadable(err), true);
    setBusy(false);
    return;
  }
  setStatus("Sending the extracted signals to the local analysis service...");
  try {
    renderAnalysis(await analyzeExtraction(extraction));
    setStatus("Analysis complete. Results are potential signals only, not legal findings.");
  } catch (err) {
    setStatus(describeError(err instanceof AnalyzeError ? err : { kind: "other", message: err?.message }), true);
  } finally {
    setBusy(false);
  }
}

async function copyJson() {
  const area = $("json");
  try {
    await navigator.clipboard.writeText(area.value);
    setStatus("JSON copied.");
  } catch {
    area.select();
    setStatus("Copy blocked; the JSON is selected, press Ctrl/Cmd+C.", true);
  }
}

$("analyze").addEventListener("click", analyze);
$("extract").addEventListener("click", extract);
$("copy").addEventListener("click", copyJson);
