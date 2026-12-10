// Pure helpers for the popup. No DOM access, so they can be unit-tested in Node.

export const KIND_ORDER = ["dialog", "banner", "checkbox", "radio", "button", "label", "link"];

export function isExtractionResult(result) {
  return (
    result !== null &&
    typeof result === "object" &&
    typeof result.schema_version === "string" &&
    Array.isArray(result.elements) &&
    result.page !== null && typeof result.page === "object" &&
    result.stats !== null && typeof result.stats === "object"
  );
}

export function summarize(result) {
  if (!isExtractionResult(result)) throw new TypeError("not an extraction result");
  const counts = Object.fromEntries(KIND_ORDER.map((k) => [k, 0]));
  let checked = 0;
  let preselected = 0;
  let unknownContrast = 0;
  for (const el of result.elements) {
    counts[el.kind] = (counts[el.kind] || 0) + 1;
    if (el.state?.checked === true) checked++;
    if (el.state?.preselected === true) preselected++;
    if (el.style?.contrast_ratio === null || el.style?.contrast_ratio === undefined) unknownContrast++;
  }
  const ex = result.stats.excluded || {};
  const facts = [
    `${result.elements.length} elements returned from ${result.stats.candidates_scanned} candidates scanned.`,
    `${checked} checked, ${preselected} marked checked in the page's own HTML.`,
    `Excluded: ${ex.not_visible || 0} not visible, ${ex.boilerplate || 0} navigation/footer, ` +
      `${ex.repeated || 0} repeated, ${ex.over_limit || 0} over the ${result.limits?.maxElements ?? "?"}-element limit.`,
    `Colour contrast unavailable for ${unknownContrast} element(s) (no text drawn, or an image/unparsed background).`,
  ];
  if (result.stats.truncated) facts.push("Output was truncated by a limit; some candidates are not included.");
  return { counts, total: result.elements.length, checked, preselected, unknownContrast, facts };
}

export function describeElement(el) {
  const text = el.kind === "checkbox" || el.kind === "radio" ? el.label_text || el.text : el.text;
  const chips = [];
  if (el.state?.checked === true) chips.push("checked");
  if (el.state?.preselected === true) chips.push("checked in page HTML");
  if (el.state?.changed_since_load === true) chips.push("changed since load");
  if (el.state?.disabled === true) chips.push("disabled");
  if (el.style?.contrast_ratio != null) chips.push(`contrast ${el.style.contrast_ratio}:1`);
  if (el.style?.font_weight != null) chips.push(`weight ${el.style.font_weight}`);
  if (el.rect) chips.push(`${Math.round(el.rect.width)}×${Math.round(el.rect.height)} px`);
  if (el.style_measured_on === "associated_label") chips.push("style from label");
  return { id: el.id, kind: el.kind, text: text || "(no text)", chips };
}
