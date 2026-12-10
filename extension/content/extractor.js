/*
 * Page signal extractor (content script, injected on demand by the popup via chrome.scripting).
 *
 * Collects a bounded set of candidate UI elements and their structural/visual attributes.
 * It reads the page only: it makes no network requests, never reads form-field values (only the checked
 * state of checkboxes/radios and the label of button-type inputs), and returns plain JSON to the caller.
 * The output is raw signal data. Appearance and markup do not establish intent and are not a
 * dark-pattern judgement.
 */
(() => {
  "use strict";

  const SCHEMA_VERSION = "0.1.0";
  const LIMITS = Object.freeze({
    maxElements: 300, // elements returned
    maxTextChars: 200, // per text field
    maxScanned: 5000, // candidate nodes examined
    maxRepeatsPerText: 3, // identical (kind, text) link/button/label/banner kept
    maxDurationMs: 2000, // scanning time budget
  });

  // When over the limit, kinds earlier in this list are kept first.
  const KIND_PRIORITY = ["dialog", "banner", "checkbox", "radio", "button", "label", "link"];
  const DEDUPED_KINDS = new Set(["link", "button", "label", "banner"]);
  const BOILERPLATE_KINDS = new Set(["link", "button", "label"]);
  const BOILERPLATE_SELECTOR = "nav,[role=navigation],footer,[role=contentinfo]";

  const BANNER_HINT_TOKENS = [
    "banner", "promo", "promotion", "announcement", "cookie", "cookies", "consent", "popup", "modal",
    "toast", "snackbar", "countdown", "timer", "offer", "notification",
  ];
  const BANNER_HINT_SET = new Set(BANNER_HINT_TOKENS);

  const CANDIDATE_SELECTOR = [
    "button", "a[href]", "label", "dialog",
    "input[type=checkbox]", "input[type=radio]", "input[type=button]", "input[type=submit]", "input[type=reset]",
    "[role=button]", "[role=checkbox]", "[role=radio]", "[role=switch]",
    "[role=dialog]", "[role=alertdialog]", "[aria-modal=true]", "[role=alert]", "[role=status]",
    ...BANNER_HINT_TOKENS.flatMap((t) => [`[class*="${t}" i]`, `[id*="${t}" i]`]),
  ].join(",");

  const round1 = (n) => Math.round(n * 10) / 10;
  const round2 = (n) => Math.round(n * 100) / 100;

  function truncate(text, max) {
    if (text.length <= max) return { text, truncated: false };
    let cut = text.slice(0, max);
    const last = cut.charCodeAt(cut.length - 1);
    if (last >= 0xd800 && last <= 0xdbff) cut = cut.slice(0, -1); // do not split a surrogate pair
    return { text: cut, truncated: true };
  }

  const normalise = (s) => (s || "").replace(/\s+/g, " ").trim();
  const firstToken = (s) => (s || "").toLowerCase().trim().split(/\s+/)[0] || null;

  function hintToken(el) {
    const raw = `${typeof el.className === "string" ? el.className : ""} ${el.id || ""}`.toLowerCase();
    for (const tok of raw.split(/[^a-z0-9]+/)) if (BANNER_HINT_SET.has(tok)) return tok;
    return null;
  }

  // Returns { kind, detectedBy } or null. Order matters: semantic controls win over banner hints.
  function classify(el) {
    const tag = el.localName;
    const role = firstToken(el.getAttribute("role"));
    if (tag === "html" || tag === "body") return null;

    if (tag === "dialog") return el.open ? { kind: "dialog", detectedBy: "tag:dialog" } : null;
    if (role === "dialog" || role === "alertdialog") return { kind: "dialog", detectedBy: `role:${role}` };
    if (el.getAttribute("aria-modal") === "true") return { kind: "dialog", detectedBy: "aria-modal" };

    if (tag === "input") {
      const type = (el.getAttribute("type") || "").toLowerCase();
      if (type === "checkbox") return { kind: "checkbox", detectedBy: "tag:input[checkbox]" };
      if (type === "radio") return { kind: "radio", detectedBy: "tag:input[radio]" };
      if (type === "button" || type === "submit" || type === "reset") {
        return { kind: "button", detectedBy: `tag:input[${type}]` };
      }
      return null; // text, password, email, hidden... are never extracted
    }
    if (role === "checkbox" || role === "switch") return { kind: "checkbox", detectedBy: `role:${role}` };
    if (role === "radio") return { kind: "radio", detectedBy: "role:radio" };
    if (role === "button") return { kind: "button", detectedBy: "role:button" };
    if (tag === "button") return { kind: "button", detectedBy: "tag:button" };
    if (tag === "a" && el.hasAttribute("href")) return { kind: "link", detectedBy: "tag:a" };
    if (tag === "label") return { kind: "label", detectedBy: "tag:label" };
    if (role === "alert" || role === "status") return { kind: "banner", detectedBy: `role:${role}` };
    const hint = hintToken(el);
    if (hint) return { kind: "banner", detectedBy: `hint:${hint}` };
    return null;
  }

  function ancestorHidden(el, win) {
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const cs = win.getComputedStyle(n);
      if (cs.display === "none" || cs.visibility === "hidden" || cs.visibility === "collapse" || cs.opacity === "0") {
        return true;
      }
    }
    return false;
  }

  function isRendered(el, win) {
    if (typeof el.checkVisibility === "function") {
      if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    } else if (ancestorHidden(el, win)) {
      return false;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    if (r.right + win.scrollX <= 0 || r.bottom + win.scrollY <= 0) return false; // off-canvas above/left
    return true;
  }

  // ---- colour handling -------------------------------------------------------------------------------------
  function parseColor(str) {
    if (!str) return null;
    const s = str.trim().toLowerCase();
    if (s === "transparent") return { r: 0, g: 0, b: 0, a: 0 };
    let m = s.match(/^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/);
    if (m) return { r: +m[1], g: +m[2], b: +m[3], a: m[4] === undefined ? 1 : alpha(m[4]) };
    m = s.match(/^color\(srgb\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)(?:\s*\/\s*([\d.]+%?))?\s*\)$/);
    if (m) return { r: +m[1] * 255, g: +m[2] * 255, b: +m[3] * 255, a: m[4] === undefined ? 1 : alpha(m[4]) };
    return null; // other colour spaces are reported as unknown, not guessed
  }
  const alpha = (v) => (v.endsWith("%") ? parseFloat(v) / 100 : parseFloat(v));

  const over = (top, bottom) => {
    const a = top.a + bottom.a * (1 - top.a);
    if (a === 0) return { r: 0, g: 0, b: 0, a: 0 };
    const mix = (t, b) => (t * top.a + b * bottom.a * (1 - top.a)) / a;
    return { r: mix(top.r, bottom.r), g: mix(top.g, bottom.g), b: mix(top.b, bottom.b), a };
  };

  // Effective opaque background behind `el`, or { color: null } when it cannot be determined reliably.
  function effectiveBackground(el, win) {
    const translucent = []; // layers with 0 < alpha < 1, nearest first
    let base = null; // first fully opaque layer
    let source = null;
    let depth = 0;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement, depth++) {
      const cs = win.getComputedStyle(n);
      if (cs.backgroundImage && cs.backgroundImage !== "none") return { color: null, source: "background_image" };
      const c = parseColor(cs.backgroundColor);
      if (!c) return { color: null, source: "unparsed_color" };
      if (c.a > 0) {
        if (source === null) source = depth === 0 ? "self" : "ancestor";
        if (c.a >= 1) { base = c; break; }
        translucent.push(c);
      }
    }
    const assumed = base === null;
    let result = base || { r: 255, g: 255, b: 255, a: 1 };
    for (let i = translucent.length - 1; i >= 0; i--) result = over(translucent[i], result);
    return { color: result, source: assumed ? (source ? `${source}+assumed_canvas_white` : "assumed_canvas_white") : source };
  }

  const channel = (v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  const luminance = (c) => 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
  const hex = (c) => `#${[c.r, c.g, c.b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;

  function styleSignals(el, win, drawsText) {
    const cs = win.getComputedStyle(el);
    const fg = parseColor(cs.color);
    const bg = effectiveBackground(el, win);
    let opacity = 1;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) opacity *= parseFloat(win.getComputedStyle(n).opacity) || 0;

    let contrast = null;
    let fgOpaque = null;
    if (drawsText && fg && bg.color) {
      fgOpaque = fg.a < 1 ? over(fg, bg.color) : fg;
      const l1 = luminance(fgOpaque);
      const l2 = luminance(bg.color);
      contrast = round2((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05));
    }
    const weight = parseInt(cs.fontWeight, 10);
    return {
      color: fg ? hex(fg) : null,
      background_color: bg.color ? hex(bg.color) : null,
      background_source: bg.source, // self | ancestor | assumed_canvas_white | background_image | unparsed_color
      font_weight: Number.isFinite(weight) ? weight : null,
      font_size_px: round1(parseFloat(cs.fontSize) || 0),
      contrast_ratio: contrast, // WCAG text/background ratio from computed styles; null when unknown or no text is drawn
      opacity: round2(opacity),
    };
  }

  // ---- text and state --------------------------------------------------------------------------------------
  function rawText(el) {
    if (el.localName === "input") return el.getAttribute("value") || ""; // button-type inputs only (see classify)
    return el.innerText !== undefined ? el.innerText : el.textContent || "";
  }

  function labelText(el, doc) {
    if (el.labels && el.labels.length) return Array.from(el.labels, (l) => rawText(l)).join(" ");
    const aria = el.getAttribute("aria-label");
    if (aria) return aria;
    const by = el.getAttribute("aria-labelledby");
    if (by) return by.split(/\s+/).map((id) => doc.getElementById(id)).filter(Boolean).map(rawText).join(" ");
    const wrapping = el.closest("label");
    return wrapping ? rawText(wrapping) : "";
  }

  function stateSignals(el, kind) {
    const ariaDisabled = el.getAttribute("aria-disabled") === "true";
    const state = { checked: null, preselected: null, changed_since_load: null, disabled: null, required: null };
    if (kind === "checkbox" || kind === "radio") {
      if (el.localName === "input") {
        state.checked = el.checked;
        state.preselected = el.defaultChecked; // true only if the page's own HTML marked it checked
        state.changed_since_load = el.checked !== el.defaultChecked;
        state.required = el.required;
      } else {
        const a = el.getAttribute("aria-checked");
        state.checked = a === "true" ? true : a === "false" ? false : null;
        state.required = el.getAttribute("aria-required") === "true" ? true : null;
      }
      state.disabled = !!el.disabled || ariaDisabled;
    } else if (kind === "button") {
      state.disabled = !!el.disabled || ariaDisabled;
    }
    return state;
  }

  function implicitRole(el, kind) {
    if (kind === "dialog") return "dialog";
    if (kind === "checkbox") return "checkbox";
    if (kind === "radio") return "radio";
    if (kind === "button") return "button";
    if (kind === "link") return "link";
    return null;
  }

  function depthOf(el) {
    let d = 0;
    for (let n = el.parentElement; n; n = n.parentElement) d++;
    return d;
  }

  // ---- main ------------------------------------------------------------------------------------------------
  function extract(doc = document, win = window) {
    const started = win.performance.now();
    const excluded = { not_visible: 0, boilerplate: 0, repeated: 0, over_limit: 0 };
    const buckets = Object.fromEntries(KIND_PRIORITY.map((k) => [k, []]));
    const repeats = new Map();
    let scanned = 0;
    let stoppedBy = null;

    const nodes = doc.querySelectorAll(CANDIDATE_SELECTOR);
    for (let i = 0; i < nodes.length; i++) {
      if (scanned >= LIMITS.maxScanned) { stoppedBy = "max_scanned"; break; }
      if (win.performance.now() - started > LIMITS.maxDurationMs) { stoppedBy = "time_budget"; break; }
      const el = nodes[i];
      scanned++;

      const cls = classify(el);
      if (!cls) continue;
      const { kind, detectedBy } = cls;

      if (BOILERPLATE_KINDS.has(kind) && el.closest(BOILERPLATE_SELECTOR)) { excluded.boilerplate++; continue; }

      // Visually hidden native checkboxes/radios are common (custom-styled controls): fall back to their label.
      let styleTarget = el;
      let proxyLabel = false;
      if (!isRendered(el, win)) {
        const proxy = (kind === "checkbox" || kind === "radio") && el.labels && el.labels[0];
        if (proxy && isRendered(proxy, win)) { styleTarget = proxy; proxyLabel = true; }
        else { excluded.not_visible++; continue; }
      }

      let text = normalise(rawText(el));
      if (!text) text = normalise(el.getAttribute("aria-label") || el.getAttribute("title") || "");
      const label = kind === "checkbox" || kind === "radio" ? normalise(labelText(el, doc)) : "";

      if (DEDUPED_KINDS.has(kind) && text) {
        const key = `${kind}|${text.toLowerCase()}`;
        const n = (repeats.get(key) || 0) + 1;
        repeats.set(key, n);
        if (n > LIMITS.maxRepeatsPerText) { excluded.repeated++; continue; }
      }
      buckets[kind].push({ el, idx: i, kind, detectedBy, text, label, styleTarget, proxyLabel });
    }

    // Keep the highest-priority kinds first when over the limit, then restore document order.
    const selected = [];
    for (const kind of KIND_PRIORITY) {
      for (const entry of buckets[kind]) {
        if (selected.length < LIMITS.maxElements) selected.push(entry);
        else excluded.over_limit++;
      }
    }
    selected.sort((a, b) => a.idx - b.idx);

    const idOf = new Map();
    selected.forEach((e, n) => idOf.set(e.el, `e${n + 1}`));

    const scrollX = win.scrollX;
    const scrollY = win.scrollY;
    const vw = win.innerWidth;
    const vh = win.innerHeight;
    const elements = selected.map((e) => {
      const { el, kind } = e;
      const r = e.styleTarget.getBoundingClientRect();
      const t = truncate(e.text, LIMITS.maxTextChars);
      const l = truncate(e.label, LIMITS.maxTextChars);
      const ariaLabel = truncate(normalise(el.getAttribute("aria-label") || ""), LIMITS.maxTextChars).text;
      let parentId = null;
      for (let n = el.parentElement; n; n = n.parentElement) {
        if (idOf.has(n)) { parentId = idOf.get(n); break; }
      }
      const explicitRole = firstToken(el.getAttribute("role"));
      return {
        id: idOf.get(el),
        kind,
        tag: el.localName,
        detected_by: e.detectedBy,
        role: explicitRole || implicitRole(el, kind),
        role_source: explicitRole ? "explicit" : implicitRole(el, kind) ? "implicit" : null,
        text: t.text,
        text_length: e.text.length,
        text_truncated: t.truncated,
        aria_label: ariaLabel || null,
        label_text: kind === "checkbox" || kind === "radio" ? l.text : null,
        control_name: kind === "checkbox" || kind === "radio" ? truncate(el.getAttribute("name") || "", 80).text || null : null,
        state: stateSignals(el, kind),
        style: styleSignals(e.styleTarget, win, e.proxyLabel || !(el.localName === "input" && (kind === "checkbox" || kind === "radio"))),
        style_measured_on: e.proxyLabel ? "associated_label" : "element",
        rect: { x: round1(r.left + scrollX), y: round1(r.top + scrollY), width: round1(r.width), height: round1(r.height) },
        in_viewport: r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw,
        depth: depthOf(el),
        parent_id: parentId,
        same_origin_link: kind === "link" ? sameOrigin(el, win) : null,
      };
    });

    return {
      schema_version: SCHEMA_VERSION,
      extracted_at: new Date().toISOString(),
      page: {
        // Query string and fragment are dropped: they often carry tokens or personal identifiers.
        url: `${win.location.origin}${win.location.pathname}`,
        title: truncate(normalise(doc.title), 120).text,
        lang: doc.documentElement.lang || null,
        viewport: { width: vw, height: vh },
        scroll: { x: round1(scrollX), y: round1(scrollY) },
        document_size: { width: doc.documentElement.scrollWidth, height: doc.documentElement.scrollHeight },
        frame: win === win.top ? "top" : "subframe",
      },
      limits: { ...LIMITS },
      stats: {
        candidates_scanned: scanned,
        candidates_total_in_document: nodes.length,
        returned: elements.length,
        excluded,
        truncated: stoppedBy !== null || excluded.over_limit > 0,
        stopped_by: stoppedBy,
        duration_ms: round1(win.performance.now() - started),
      },
      elements,
      notices: [
        "Raw page signals only. Appearance and markup do not establish intent and are not a dark-pattern judgement.",
        "Not covered: content inside iframes and shadow DOM, text outside the listed element kinds, and anything not rendered at extraction time.",
        "preselected is true only when the page's own HTML marked the control checked; scripts that check a box after load are not distinguished from user action unless state.changed_since_load is true.",
        "Form-field values are never read.",
      ],
    };
  }

  function sameOrigin(el, win) {
    try {
      return new URL(el.href, win.location.href).origin === win.location.origin;
    } catch {
      return null;
    }
  }

  globalThis.__dpdExtract = extract;
})();
