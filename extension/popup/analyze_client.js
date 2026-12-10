// The ONLY place in the extension that talks to the network, and only to the local backend declared in
// manifest.json host_permissions. It is called only after the user clicks "Analyze page".
import { isAnalysisReport } from "./analysis_view.js";

export const ANALYZE_URL = "http://127.0.0.1:8000/analyze";
export const MAX_REQUEST_BYTES = 1024 * 1024; // matches the backend limit
export const TIMEOUT_MS = 10000;

export class AnalyzeError extends Error {
  constructor(kind, message, details = {}) {
    super(message);
    this.name = "AnalyzeError";
    this.kind = kind; // payload_too_large | backend_unreachable | timeout | http_error | invalid_response
    this.status = details.status ?? null;
    this.code = details.code ?? null;
  }
}

const isAbort = (err) => err?.name === "AbortError";

export async function analyzeExtraction(extraction, { fetchImpl = globalThis.fetch.bind(globalThis), timeoutMs = TIMEOUT_MS } = {}) {
  const body = JSON.stringify({ extraction });
  if (new TextEncoder().encode(body).length > MAX_REQUEST_BYTES) {
    throw new AnalyzeError("payload_too_large", "The page signals exceed the 1 MiB request limit.");
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    let response;
    try {
      response = await fetchImpl(ANALYZE_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body,
        credentials: "omit",
        cache: "no-store",
        referrerPolicy: "no-referrer",
        signal: controller.signal,
      });
    } catch (err) {
      if (isAbort(err)) throw new AnalyzeError("timeout", "The analysis service did not answer in time.");
      throw new AnalyzeError("backend_unreachable", "Could not connect to the analysis service.");
    }

    let text;
    try {
      text = await response.text();
    } catch (err) {
      if (isAbort(err)) throw new AnalyzeError("timeout", "The analysis service did not finish answering in time.");
      throw new AnalyzeError("invalid_response", "The response could not be read.");
    }

    if (!response.ok) {
      let code = null;
      let message = `HTTP ${response.status}`;
      try {
        const e = JSON.parse(text)?.error;
        if (typeof e?.code === "string") code = e.code;
        if (typeof e?.message === "string") message = e.message.slice(0, 300);
      } catch {
        // non-JSON error body: keep the generic message
      }
      throw new AnalyzeError("http_error", message, { status: response.status, code });
    }

    let data;
    try {
      data = JSON.parse(text);
    } catch {
      throw new AnalyzeError("invalid_response", "The response was not valid JSON.");
    }
    if (!isAnalysisReport(data)) throw new AnalyzeError("invalid_response", "The response was not a valid analysis report.");
    return data;
  } finally {
    clearTimeout(timer);
  }
}
