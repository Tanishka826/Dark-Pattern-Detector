// Pure helpers: validate the backend's analysis report and turn it into display text. No DOM, no network.
// Wording rule: a rule result is never presented as a clean page or a confirmed violation.

export const RULE_FIELD = {
  "BS-001": "options",
  "BS-002": "cart_lines",
  "II-001": "control_pairs",
  "DP-001": "price_observations",
  "NG-001": "prompt_events",
};

export const STATUS = {
  triggered: {
    label: "triggered",
    tone: "signal",
    gloss: "A potential signal was found in the supplied data. It is not a legal finding.",
  },
  not_triggered: {
    label: "not_triggered",
    tone: "none",
    gloss: "Checked, and no signal was found in the supplied data. This is not a guarantee about the page.",
  },
  insufficient_signals: {
    label: "insufficient_signals",
    tone: "unknown",
    gloss: "Inconclusive: not enough information to check. It is neither a finding nor evidence about the page either way.",
  },
};

const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x);
const isStr = (x) => typeof x === "string";
const isNum = (x) => typeof x === "number" && Number.isFinite(x);

export function isAnalysisReport(r) {
  if (!isObj(r) || !isStr(r.pipeline_version) || !isStr(r.interpretation_notice)) return false;
  if (r.classifier_enabled !== false) return false; // this extension only ever displays rule-based results
  if (!isObj(r.source) || !isStr(r.source.page_url) || !isNum(r.source.element_count)) return false;
  const c = r.rules;
  if (!isObj(c) || !["total", "assessed", "inconclusive", "triggered", "not_triggered"].every((k) => isNum(c[k]))) return false;
  if (!Array.isArray(c.per_rule) || c.per_rule.length !== c.total) return false;
  for (const s of c.per_rule) {
    if (!isObj(s) || !isStr(s.rule_id) || !isStr(s.title) || !Object.hasOwn(STATUS, s.status)) return false;
    if (!Array.isArray(s.missing) || !s.missing.every((m) => isObj(m) && isStr(m.path))) return false;
  }
  if (!Array.isArray(r.fields) || !r.fields.every((f) => isObj(f) && isStr(f.field) && isStr(f.status) && isStr(f.reason))) return false;
  if (!Array.isArray(r.coverage_warnings) || !r.coverage_warnings.every(isStr)) return false;
  if (!Array.isArray(r.findings)) return false;
  for (const f of r.findings) {
    if (!isObj(f) || !isObj(f.finding) || !isStr(f.finding.category) || !Array.isArray(f.finding.sources)) return false;
    if (!Array.isArray(f.element_ids) || !f.element_ids.every(isStr)) return false;
  }
  return true;
}

export function buildAnalysisView(report) {
  if (!isAnalysisReport(report)) throw new TypeError("not an analysis report");
  const c = report.rules;
  const counts = { triggered: 0, not_triggered: 0, insufficient_signals: 0 };
  const rules = c.per_rule.map((s) => {
    counts[s.status]++;
    const evidence = [];
    for (const f of report.findings) {
      for (const src of f.finding.sources) {
        if (src.source_id !== s.rule_id) continue;
        for (const ev of src.evidence ?? []) {
          evidence.push({ description: String(ev.description), elementIds: [...f.element_ids] });
        }
      }
    }
    const field = report.fields.find((x) => x.field === RULE_FIELD[s.rule_id]) ?? null;
    return {
      id: s.rule_id,
      title: s.title,
      category: s.category ?? null,
      status: s.status,
      label: STATUS[s.status].label,
      tone: STATUS[s.status].tone,
      gloss: STATUS[s.status].gloss,
      evidence,
      missing: s.missing.map((m) => ({ path: m.path, refersTo: m.refers_to ?? null })),
      fieldNote: field && s.status === "insufficient_signals" ? { field: field.field, status: field.status, reason: field.reason } : null,
    };
  });
  return {
    headline: `${c.assessed} of ${c.total} checks reached a conclusion; ${c.inconclusive} were inconclusive.`,
    counts,
    rules,
    warnings: [...report.coverage_warnings],
    notice: report.interpretation_notice,
    classifierNote: "Text classifier: off. Only rule-based checks are shown.",
    source: { url: report.source.page_url, elements: report.source.element_count },
  };
}

export function describeError(err) {
  switch (err?.kind) {
    case "backend_unreachable":
      return "Could not reach the local analysis service at http://127.0.0.1:8000, so nothing was sent. Is it running? Start it in a terminal with: PYTHONPATH=backend python -m app.serve";
    case "timeout":
      return "The local analysis service did not answer in time. It may be busy or stuck; try again, or restart it.";
    case "payload_too_large":
      return "This page's signals are larger than the 1 MiB limit, so they were not analysed.";
    case "invalid_response":
      return "The service answered, but its response was not a valid analysis report, so it was not displayed.";
    case "http_error": {
      const status = err.status ?? 0;
      if (err.code === "payload_too_large") return "The service rejected the request as larger than its 1 MiB limit.";
      if (status >= 500) return `The service reported an internal error (HTTP ${status}). Nothing was analysed.`;
      return `The service rejected the request (HTTP ${status}${err.code ? `, ${err.code}` : ""}): ${err.message}`;
    }
    default:
      return `Analysis failed: ${err?.message ?? "unknown error"}`;
  }
}
