# Dark Pattern Detector

B.Tech CSE AI/ML project: detect potentially deceptive UI patterns ("dark patterns") on e-commerce pages,
explain why they were flagged, and show findings in a Chrome extension.

> **Honesty note:** outputs are indicative signals only. The tool never states that a page is legally
> compliant or non-compliant. Any model trained on illustrative smoke-test data has no research-grade
> performance claims.

## Status

| Stage | Scope | State |
|---|---|---|
| 1 | Scaffold, config, `/health`, tests | done |
| 2 | Text classifier interface + baseline (TF-IDF + LR / SVM) | done (smoke-test data only) |
| 3 | Rule engine (structural signals) | done (unit-tested; not validated on real pages) |
| 4 | Aggregation engine (this stage); `/analyze` endpoint, explanations, page score still planned | aggregation done (provisional policy) |
| 5A | Extension scaffold + page signal extraction (local preview only) | done |
| 5B | Signal mapping: extension JSON to rule-engine inputs (offline, no endpoint) | done |
| 5C | Local analysis pipeline (mapping + rules + aggregation), rule hardening, CLI summary; classifier off by default | done |
| 5D | Local `/analyze` endpoint (localhost-only, 1 MiB limit) + popup **Analyze page** button showing rule statuses | done |
| 5E+ | Highlighting elements on the page, UI to designate accept/decline pairs, a source for costs | planned |
| 6 | Evaluation harness, transformer experiments | planned |

## Layout

```
backend/
  app/
    main.py, config.py     FastAPI application and settings
    ml/
      interface.py         TextClassifier ABC, Prediction, TrainingMetadata, NotFittedError
      labels.py            illustrative placeholder label set
      preprocessing.py     normalize_text (NFKC, lowercase, whitespace, truncation)
      dataset.py           CSV loader/validator (columns: text,label)
      baselines.py         TF-IDF + LogisticRegression / LinearSVC (SklearnTextClassifier)
      persistence.py       save_model / load_model (joblib artifact, format-checked)
      training.py          train_model / train_and_save + CLI
    rules/                 deterministic structural rule engine (no ML, no network)
      models.py            input signals (PageSignals and parts)
      config.py            RuleConfig: all thresholds
      taxonomy.py          RuleCategory, RuleStatus, CCPA reference, disclaimer
      results.py           Evidence, RuleResult, RuleReport
      base.py              Rule ABC
      basket_sneaking.py   BS-001, BS-002
      interface_interference.py  II-001
      drip_pricing.py      DP-001
      nagging.py           NG-001
      engine.py            RuleEngine
    aggregation/           merges classifier + rule outputs into one finding report
      models.py            Finding, FindingSource, AggregatedReport, notices
      config.py            AggregationConfig (all provisional)
      inputs.py            ElementPrediction, classify_elements, AggregationInputError
      adapters.py          normalise predictions / rule results into candidates
      aggregator.py        Aggregator (merge, conflicts, warnings)
    pipeline.py            analyze_extraction: mapping -> rules -> aggregation (+ opt-in experimental classifier)
    analyze_api.py         POST /analyze: size limit, loopback guards, validation, no logging/persistence of page data
    serve.py               launcher: python -m app.serve (binds 127.0.0.1 only)
    signals/               maps extension JSON onto rule-engine inputs (pure, offline)
      extraction.py        typed + validated model of the extractor's JSON (schema 0.1.x)
      mapping.py           map_extraction, classifier_inputs, PairHint, MappingResult
      cli.py               local analysis: python -m app.signals.cli extraction.json (uses the pipeline)
  tests/                   pytest unit tests (tests/fixtures/extraction_sample.json = real extractor output)
extension/                 Chrome extension (Manifest V3, plain JS/HTML/CSS, no build step)
  manifest.json            permissions: activeTab + scripting only
  content/extractor.js     on-demand page signal extractor
  popup/                   popup.html/.css/.js, summarize.js, analysis_view.js (pure), analyze_client.js (the only network code)
  test/                    fixture page + real-Chrome check scripts (Node)
data/smoke_test/           illustrative smoke-test CSV (NOT real data; see its README)
models/                    generated model artifacts (git-ignored)
requirements.txt           Python dependencies
pytest.ini                 test configuration
.env.example               configuration template (copy to .env)
```

## Text classifier interface (Stage 2)

Every text model implements `TextClassifier` (`fit`, `predict`, `predict_one`, `labels`, `is_fitted`, `name`),
so later models (e.g. DistilBERT/RoBERTa) can be dropped in. `predict` returns `Prediction` objects:
`label`, `score`, `scores` (per label, sums to 1), `score_type`, `model_name`.

`score_type` matters: Logistic Regression gives `"probability"`; the Linear SVM has no probabilities, so
its scores are a softmax over margins (`"margin_softmax"`), a relative ranking and **not** calibrated.
Neither should be read as the chance a pattern is truly present.

Model keys: `logreg`, `linear_svm`. Paths come from `DPD_DATASET_PATH` / `DPD_MODEL_DIR`
(relative paths resolve against the project root).

### Train a baseline and use it

```bash
source .venv/bin/activate
PYTHONPATH=backend python -m app.ml.training --model logreg       # -> models/logreg.joblib
PYTHONPATH=backend python -m app.ml.training --model linear_svm   # -> models/linear_svm.joblib
```

```python
# PYTHONPATH=backend python
from app.ml.persistence import load_model
clf, meta = load_model("models/logreg.joblib")
print(clf.predict_one("Only 2 left in stock").to_dict())
```

Use your own labelled CSV with `--dataset path/to/data.csv` (UTF-8, columns `text,label`).

> **Smoke-test data only.** The bundled 40-row CSV is hand-written and illustrative. It checks that
> training, prediction and serialization work. Models trained on it have no meaningful accuracy, and
> no performance figures should be quoted from it.
> **Security:** model files are pickles. Only load model files you created yourself.

## Structural rule engine (Stage 3)

Deterministic checks over **explicit structured signals** that the (future) extension would extract. The
engine cannot infer hidden page behaviour from text, and it is independent of the ML classifier. No HTTP
endpoint exists for it yet.

```python
# PYTHONPATH=backend python
from app.rules import PageSignals, RuleEngine
signals = PageSignals(options=[{"element_id": "gift", "label": "Gift wrap", "preselected": True, "cost_amount": 49}])
report = RuleEngine().evaluate(signals)
print(report.triggered_rule_ids)          # ['BS-001']
print(report.model_dump_json(indent=2))   # full structured findings
```

### Result semantics

Every rule returns one `RuleResult` with `rule_id`, `category`, `status`, `explanation`, `evidence`
(supporting signals), `missing_signals`, `thresholds`, `ccpa_reference` and `disclaimer`.

| status | meaning |
|---|---|
| `triggered` | The supplied signals met the rule's conditions. A *potential signal*, not a legal finding. |
| `not_triggered` | Signals were sufficient and the conditions were not met. Not a statement of compliance. |
| `insufficient_signals` | A signal was missing/ambiguous **and could change the outcome**. Never treated as evidence. |

`not_triggered` is only returned when nothing missing or ambiguous could have flipped the result. Empty or
absent input lists always give `insufficient_signals` (nothing was assessed), and so does a price listing with no
lines (an unusable observation, not proof that nothing was shown). A `triggered` result may still list
`missing_signals` for other items. This is enforced by sweep tests (`test_rules_unknown_handling.py`): for every
combination of known and unknown inputs, `not_triggered` is only allowed if no way of filling in the unknowns
could have triggered the rule.

### Rules, required signals and default thresholds

Defaults live in `RuleConfig` (`backend/app/rules/config.py`). They are conservative heuristics for this
prototype, **not** values from the Guidelines and **not** empirically validated.

| ID | Category | Triggers when | Required signals | Default thresholds |
|---|---|---|---|---|
| BS-001 | Basket sneaking | An option `preselected` at initial render carries a cost or commitment | `options[].preselected`; unless a positive signal is present, **both** `cost_amount` and `is_commitment` must be known (one unknown is `insufficient_signals`, not negative) | cost >= 0.01 (`bs_min_cost_amount`) |
| BS-002 | Basket sneaking | A cart line with a cost has `added_by_user == False` | `cart_lines[].added_by_user`, `amount` | amount >= 0.01 |
| II-001 | Interface interference | The decline control is de-emphasised vs the accept control on >= 2 of 3 indicators | `control_pairs[]` with `contrast_ratio`, `width_px`+`height_px`, `font_weight` for both controls | decline contrast <= 0.5 x accept; decline area <= 0.5 x accept; accept weight - decline weight >= 300; min 2 indicators |
| DP-001 | Drip pricing | A mandatory charge first appears at a late stage and was absent from earlier observed stages | `price_observations` incl. a `product` baseline and a late stage, none of the compared listings empty; component `key`, `amount`, `kind`, `mandatory` | late stages = checkout, payment; kinds = shipping, fee, other (tax excluded); amount >= 0.01 |
| NG-001 | Nagging | The same prompt, not caused by the user, is shown >= 3 times in 600 s, >= 2 of them after being dismissed | `prompt_events[]` with `prompt_key`, `event`, `timestamp_ms`, `user_initiated == False` | window 600 s; min shown 3; min re-shown after dismissal 2 |

Boundaries are inclusive (a value exactly at the threshold counts).

### CCPA category mapping

Each result carries a `ccpa_reference` with the **category name only** (e.g. "Basket sneaking"). The names and
the rule descriptions come from the project synopsis (Section 2, Table 2, Section 9.5). The reference is
marked `verified_against_official_text: false`: the Annexure I wording has **not** been checked, no provision
text is quoted, and nothing here is a statement that a provision was violated. Verify against the official
notification before the explanation module (Stage 4) cites any text.

### Assumptions and limitations

- The extractor (Stage 5) must supply the signals correctly; rules are only as good as that input. Nothing
  here has been tested on real pages.
- Amounts are assumed to be in one currency. `price_observations` must be a *complete* listing of price
  lines at that stage, and `key` must be stable across stages (matching is case/whitespace-insensitive).
- BS-001 reads `preselected` as "selected before any user interaction"; it cannot tell whether the cost was
  otherwise clearly disclosed. BS-002 depends on the extractor tracking which cart additions came from user actions.
- II-001 uses computed style only (contrast, size, weight). It cannot see layout position, colour semantics,
  or whether the decline option exists at all. The 0.5 / 300 / 2-of-3 thresholds are heuristics.
- DP-001 excludes taxes by default (a choice to limit false positives, not a legal position) and checks only
  stage presence, not disclosure elsewhere (e.g. a footnote). Cart-stage first appearances are not flagged by default.
- NG-001 counts a `shown` event only when `user_initiated` is explicitly `False`; unknown origin is never
  counted. It needs session-level observation by the extension.
- Not covered: Subscription trap, Bait and switch, Rogue malware (out of single-page scope per the synopsis),
  and all text-defined categories (the classifier's job).
- The illustrative ML smoke-test dataset plays no part here and says nothing about these rules' accuracy.
  Their tests check logic (positive/negative/missing/boundary/repeatability cases), not real-world performance.

- Stage 5C change: BS-001 no longer treats a preselected option with only one of cost/commitment known (and no
  positive signal) as negative, and DP-001 no longer treats an empty price listing as a baseline or as proof of
  no late charges. Both now return `insufficient_signals`. No threshold changed.

## Aggregation engine (Stage 4)

`Aggregator.aggregate(predictions=..., rule_report=...)` turns classifier predictions and a rule-engine
report into one `AggregatedReport`. It follows synopsis Section 9.6 where that section is specific, and
is otherwise deliberately conservative. No HTTP endpoint exists for it yet.

```python
# PYTHONPATH=backend python
from app.aggregation import Aggregator, classify_elements
from app.ml.persistence import load_model
from app.rules import PageSignals, RuleEngine

clf, _ = load_model("models/logreg.joblib")               # after training (see above)
preds = classify_elements(clf, [("btn1", "Hurry! Sale ends in 00:09:59")])
rules = RuleEngine().evaluate(PageSignals(options=[{"element_id": "gift", "preselected": True, "cost_amount": 49}]))
report = Aggregator().aggregate(predictions=preds, rule_report=rules)
print(report.outcome, [(f.subject_id, f.category) for f in report.findings])
print(report.coverage_warnings)
```

### Contract

**Inputs** (both optional; `None` means "not provided", which is different from an empty list):
- `predictions`: a list of `ElementPrediction(element_id, prediction, text=None)`, where `prediction` is the
  unchanged `Prediction` from the Stage 2 classifier interface. Duplicate `(element_id, model)` pairs raise
  `AggregationInputError`.
- `rule_report`: the Stage 3 `RuleReport`, unchanged. Duplicate rule ids raise `AggregationInputError`.

**Output** `AggregatedReport`: `outcome` (`findings_reported` | `no_findings_reported` | `no_inputs`),
`findings`, `superseded`, `suppressed_predictions`, `rule_outcomes`, `classifier_summary`, `coverage_warnings`,
`interpretation_notice`, and the `config` in force (`config_status` says it is provisional).

Each `Finding` has `subject_kind`/`subject_id`, `category`, `category_origin`, `sources`, `agreement`,
`conflicts_with`, `superseded_by`, `ccpa_reference` and `notes`. Each `FindingSource` preserves what its
component emitted: source type, rule id or model name, native label, score, `score_type`, the full score
distribution (classifier), rule evidence/thresholds/missing signals, and a note on what the score means.

### Behaviour

- **Merge/dedup:** two candidates merge only when subject kind, subject id and category are all exactly equal.
  Similar-looking labels, the same category on different elements, or equal id strings in different
  namespaces never merge. Rule ids are namespaced: only BS-001's subject is a DOM element id; BS-002 (cart
  line), II-001 (control pair), DP-001 (charge) and NG-001 (prompt) are never matched to a classifier element.
- **Scores are never combined.** Synopsis 9.6 says to keep the "higher confidence" when two components agree.
  That is intentionally *not* done: classifier scores come in different, uncalibrated types
  (`probability` vs `margin_softmax`) and rules carry no score. All sources are kept side by side and
  `calibrated_confidence` is always `None`. Findings are ordered by subject and category, never by score.
- **Classifier vs rule on one element, different categories:** per synopsis 9.6 the rule result is preferred
  (`conflict_policy="prefer_rules"`, the default). The classifier finding is not deleted; it moves to
  `superseded` with a reason. A separate coexisting-patterns reading is possible, which is why `"keep_all"`
  (report both, mark as conflicting) is available. Disagreeing classifiers are reported as conflicts, not resolved.
- **Classifier labels** stay in their own vocabulary. `label_to_category` can map a label onto a rule
  category, but is empty by default because the Stage 2 label set is a placeholder.
- **Benign labels** (`none`) are counted and never become findings.
- **Missing / empty / insufficient:** a missing input, a rule with `insufficient_signals`, a classifier given
  zero elements, suppressed predictions and an empty result each add an explicit `coverage_warnings` entry.
  `outcome="no_findings_reported"` and a short finding list are never evidence that a page is safe or
  compliant; `interpretation_notice` says so in every report.
- **CCPA:** rule findings carry the Stage 3 category-name reference, still marked
  `verified_against_official_text: false`. Classifier findings get no CCPA reference. No legal text is quoted.

### Provisional configuration (`AggregationConfig`)

Nothing below is specified numerically in the synopsis, so nothing has been tuned or validated.

| Setting | Default | Meaning |
|---|---|---|
| `min_score_by_type` | `{}` (nothing suppressed) | Minimum classifier score to report, per score type; score equal to the threshold is kept. Synopsis 9.4 says to tune this on a validation set, which does not exist yet. |
| `conflict_policy` | `prefer_rules` | See above. |
| `label_to_category` | `{}` | Optional classifier-label to category mapping. |
| `benign_labels` | `{"none"}` | Labels that are not findings. |

### Aggregation limitations

- With the default empty `min_score_by_type`, every non-benign argmax prediction becomes a finding, however
  low its score. Set thresholds only after they are tuned on held-out data.
- The Stage 2 labels do not overlap the Stage 3 categories, so cross-source merging cannot occur until a
  verified label mapping exists. It is covered by tests using a hypothetical mapping only.
- Matching relies on the extractor using the same `element_id` for the classified text and any rule signal
  about that element (Stage 5 work). II-001 results cannot be tied to a classifier element because its
  evidence identifies the pair, not the controls.
- Page-level scoring and explanations are not implemented. The report is not validated against real pages.

## Chrome extension: page signal extraction (Stage 5A)

A minimal Manifest V3 extension that, **only when you click its toolbar button**, extracts candidate UI
elements from the current tab and shows a local preview. The **Extract signals only** button never makes a network
request. Since Stage 5D a separate **Analyze page** button sends the signals to your local backend (see the Stage 5D
section); nothing is sent unless you click it.

### Load and use it

1. Open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, select the `extension/` folder.
2. Open any normal web page (not a `chrome://` page or the Chrome Web Store), click the extension's toolbar
   icon, then **Extract page signals**.
3. The popup shows counts by element kind, a preview list, and the raw JSON (with a Copy button).

After editing extension files, press the reload icon on its card in `chrome://extensions`.

### Permissions and privacy

- `permissions`: `activeTab` and `scripting`, nothing else. `host_permissions`: exactly `http://127.0.0.1:8000/*`
  (added in Stage 5D for the local backend; no wildcard, no remote host). No always-on content script, no
  background worker, no cookies/history/storage/webRequest. `activeTab` grants temporary access to the current
  tab only after you click the toolbar button.
- Form-field values are never read (text, password and email inputs are not even selected; only the checked
  state of checkboxes/radios and the visible label of button-type inputs are used). Cookies and storage are not touched.
- The page URL is reduced to origin + path (query string and fragment dropped). Visible text is truncated to
  200 characters per element and at most 300 elements are returned.
- Visible text of buttons/links can still contain personal data (e.g. a greeting with your name). It stays in
  the popup unless you copy it yourself.
- The popup writes page text with `textContent` only, so hostile page text cannot inject markup.

### What is extracted

Candidates: buttons (incl. `input[type=button|submit|reset]`, `role=button`), links, labels, checkboxes/radios
(native and `role=checkbox|switch|radio`), visible dialogs (`<dialog open>`, `role=dialog|alertdialog`,
`aria-modal`), and banners (`role=alert|status`, or a class/id token such as `banner`, `promo`, `cookie`,
`consent`, `countdown`). Per element: `id` (e1, e2... unique within one result, in document order), `kind`, `tag`,
`role` and `role_source`, truncated `text`, `state` (`checked`, `preselected`, `changed_since_load`, `disabled`,
`required`), `style` (colour, effective background and where it came from, `font_weight`, `font_size_px`,
`contrast_ratio`, `opacity`), `rect` (page coordinates), `in_viewport`, DOM `depth`, `parent_id` (nearest
extracted ancestor), and for controls `label_text` and `control_name`.

Excluded and counted in `stats.excluded`: not-rendered elements (display/visibility/opacity, zero size,
off-canvas), links/buttons/labels inside `nav`/`footer`, and more than 3 identical link/button/label/banner
texts. When the 300-element limit is hit, dialogs, banners, checkboxes and radios are kept before buttons,
labels and links, and `stats.truncated` is set. Visually hidden native checkboxes (custom-styled controls) are
kept and measured via their visible `<label>` (`style_measured_on: "associated_label"`).

### Limits of these signals

- They describe markup and appearance. They do not show intent and are not a dark-pattern finding.
- `preselected` is true only when the page's own HTML marks the control checked. A script that checks a box
  after load looks like `checked: true, preselected: false`, so it cannot be told apart from a user click.
- `contrast_ratio` is a WCAG ratio from computed styles. It is `null` when the background is an image or
  gradient, the colour format is unrecognised, or no text is drawn (native checkboxes/radios).
- Not covered: iframes, shadow DOM, canvas/image text, promotional text that is not in one of the element kinds
  above (urgency/scarcity messages in plain `<div>`/`<span>` are therefore not extracted yet), anything off-screen
  that is not rendered, and page state across navigations (nagging/drip pricing need a later stage).
- Banner detection from class/id tokens is a heuristic and will miss some banners and flag some non-banners.
- The extraction is not yet mapped to the rule engine's `PageSignals` or the aggregator's `element_id`s.

### Verifying the extension

```bash
source .venv/bin/activate
pytest -v                                    # includes static manifest/permission/no-network lint
node extension/test/extractor_check.mjs      # extractor + popup in headless Chrome (add a .png path for a screenshot)
node extension/test/extension_load_check.mjs # loads the unpacked extension and checks granted permissions
```

The two `node` scripts need Node 22+ and Google Chrome (set `CHROME_PATH` if it is not in
`/Applications`). `pytest` runs them automatically and skips them if Node or Chrome is missing. They run the
extractor against a synthetic fixture page and check privacy, limits and styling values against an independent
calculation. They do **not** exercise a real toolbar click (the `activeTab` grant needs a human gesture), so the
success path of `chrome.scripting.executeScript` inside the real popup is untested; the popup is tested with
stubbed `chrome.*` calls, and the real refusal path is tested inside the loaded extension. The extractor is
injected into the page's main world in those checks, whereas Chrome injects it into an isolated world.

## Signal mapping: extension JSON to rule inputs (Stage 5B)

`app.signals` turns one extension extraction into the Stage 3 `PageSignals`, offline. Nothing here sends data
anywhere. (Stage 5D adds the `/analyze` endpoint on top of this; there is no `/predict` endpoint.)

```bash
# Paste the popup's raw JSON into a file, then:
source .venv/bin/activate
PYTHONPATH=backend python -m app.signals.cli my_extraction.json                 # compact report (see Stage 5C)
PYTHONPATH=backend python -m app.signals.cli my_extraction.json --pairs pairs.json
```
`pairs.json` is optional: `[{"pair_id": "popup", "accept_element_id": "e29", "decline_element_id": "e30"}]`.

```python
from app.signals import map_extraction, classifier_inputs, PairHint
from app.rules import RuleEngine
mapping = map_extraction(payload, [PairHint(pair_id="popup", accept_element_id="e29", decline_element_id="e30")])
report = RuleEngine().evaluate(mapping.signals)
mapping.resolve_signal_path("options[0].cost_amount_or_is_commitment")   # -> "e2"
mapping.element_ids_for("control_pair", "popup")                          # -> ("e29", "e30")
```

### Mapping contract

| Rule input (`PageSignals`) | Source in the extension JSON | Result |
|---|---|---|
| `options[]` (BS-001) | each element with `kind == "checkbox"` (native checkbox, `role=checkbox`/`switch`). `element_id` = the extension `id` verbatim; `label` = `label_text`, else `text`, else `aria_label`, else `None`. | mapped (radios only with `MappingConfig(include_radios=True)`) |
| `options[].preselected` | native `<input>` only. `state.preselected == true` -> `True`. `preselected == false` and `checked == false` -> `False`. `preselected == false` but `checked == true` -> `None` (a script or the user checked it; indistinguishable). ARIA controls -> `None`. | observed or unknown |
| `options[].cost_amount`, `is_commitment` | not extracted | always `None` ("unavailable"); **never parsed from label text** |
| `control_pairs[]` (II-001) | only for caller-supplied `PairHint(pair_id, accept_element_id, decline_element_id)`; both ids must be `button` or `link` elements of this extraction. `contrast_ratio`, `font_weight` from `style`; `width_px`/`height_px` from `rect` (a 0 becomes `None`). | mapped when designated, else `needs_designation` |
| `cart_lines` (BS-002), `price_observations` (DP-001), `prompt_events` (NG-001) | not extracted (need cart/checkout/session data) | `None`, status `not_available` |

Each field gets a `FieldMapping` (`mapped` / `none_observed` / `not_available` / `needs_designation`) with a
reason. Each option gets an `OptionNote` saying whether `preselected` was `observed` or `unknown` and why, and
that cost/commitment are `unavailable`. A missing value stays `None`; the rule engine then reports
`insufficient_signals`, never evidence.

### Element IDs

The extension assigns `e1`, `e2`, ... in document order, unique **within one extraction only**. The same string is
used unchanged as `OptionControl.element_id`, `ControlVisual.element_id`, the id passed to
`classify_elements` (via `classifier_inputs`), and the `subject_id` of aggregated findings of kind `element`.
Two helpers close the loop for reporting and later highlighting:
`MappingResult.element_ids_for(subject_kind, subject_id)` (a `control_pair` finding resolves to its accept and
decline ids; cart lines, prices, prompts and page-level subjects resolve to nothing) and
`MappingResult.resolve_signal_path(...)` (rule `missing_signals` use list positions like `options[2]`; this
turns them into element ids). Do not mix ids from two different extractions; `MappingResult.source` carries
`extracted_at` and the page URL for that check.

### Input validation

`parse_extraction` validates the extractor's JSON with strict typing (no `"yes"` -> `True`), supported schema
`0.1.x` only, unique ids of the form `e<N>`, parents that exist, value ranges (contrast 1-21, weight 1-1000,
non-negative sizes) and size bounds. Unknown extra fields are ignored; missing or mistyped known fields raise
`ExtractionError` naming the offending path. Pair designations that refer to unknown ids, non-button/link
elements, identical accept/decline ids or duplicate `pair_id`s raise `ValueError`.

### Assumptions and limitations

- With only extension data today, **BS-001 cannot conclude** on real pages (cost and commitment are unknown) and
  BS-002, DP-001 and NG-001 get no input. Only II-001, with designated pairs, can fire. This is deliberate:
  mapping must not manufacture evidence. Supplying a cost needs a decision from you (e.g. parsing price text with
  a documented rule, or a structured source) and has not been made.
- Accept/decline pairing is never inferred from wording or appearance. Who designates pairs (a person, the
  classifier, a rule) is an open design question for a later stage.
- `preselected` reflects the page's HTML. Boxes checked by a script after load are reported as unknown, not as
  pre-selected, so BS-001 may under-report them.
- Radio groups are excluded by default (a group always has a selected member); revisit before enabling.
- Contrast is a computed-style value; it is `None` for image/gradient backgrounds and for elements that draw no
  text. Text and label strings may be truncated at extraction time.
- The real-extractor fixture (`backend/tests/fixtures/extraction_sample.json`) is a synthetic test page captured
  in Chrome (regenerate with `DPD_DUMP_EXTRACTION=path node extension/test/extractor_check.mjs`). The mapper has
  not been run against live shopping sites in automated tests; try it on your own extraction with the CLI above.

## Local analysis pipeline (Stage 5C)

`app.pipeline.analyze_extraction` chains the existing stages on one extension extraction, entirely offline:
signal mapping -> rule engine -> aggregation, with element ids resolved on every finding. The pipeline itself
does no I/O; Stage 5D exposes it through `POST /analyze` (below), and the CLI still runs it fully offline.

```bash
source .venv/bin/activate
PYTHONPATH=backend python -m app.signals.cli ~/dpd_extraction.json [--pairs pairs.json] [--full]
```
The CLI prints a JSON report on stdout and, on stderr, one line such as
`Rules that reached a conclusion on the supplied signals: 0 of 5 (0 triggered, 0 not triggered); inconclusive: 5.`
`--full` prints the complete `AnalysisReport`. The CLI never runs the classifier.

```python
from app.pipeline import analyze_extraction
report = analyze_extraction(payload, pair_hints)          # payload = decoded extension JSON
report.rules.summary                                      # assessed vs inconclusive
[(f.finding.category, f.element_ids) for f in report.findings]
```

### What the report contains

| Field | Meaning |
|---|---|
| `source`, `fields`, `mapping_warnings` | Extraction metadata (schema, time, page URL, element count, truncated?), the status of each rule input (`mapped` / `none_observed` / `not_available` / `needs_designation`) and the mapper's warnings, unchanged from Stage 5B. |
| `rules` | `total`, `assessed`, `inconclusive`, `triggered`, `not_triggered`, `assessment` (`none` / `partial` / `all`), a plain-language `summary`, and a per-rule entry with status, evidence subjects and `missing` signal paths resolved to element ids. "Assessed" means the rule reached a conclusion on the supplied signals; it says nothing about whether the conclusion is right. |
| `findings` | Rule-derived findings only, each with `element_ids` (e.g. a pair finding resolves to its accept and decline element ids). Never contains classifier output. |
| `outcome`, `interpretation_notice`, `coverage_warnings` | `findings_reported` / `no_findings_reported`, plus warnings for truncation (including that `not_triggered` then only covers the extracted elements), inconclusive rules, and the unvalidated/absent classifier. An empty result is never evidence that a page is safe or compliant. |
| `classifier_enabled`, `experimental` | See below. |
| `aggregated` | The full rule-only `AggregatedReport`, kept for audit. |

### The classifier is off by default (and what "experimental" means)

The only models in this project are the Stage 2 baselines, trained on a tiny illustrative smoke-test dataset.
They have no established accuracy and, on the 30-element test page, flagged 9 elements (e.g. a "Send me offers"
checkbox) at low scores. They must not be shown as findings, so the pipeline runs no classifier unless you opt in
for an experiment:

```python
from app.pipeline import ExperimentalClassifier
exp = ExperimentalClassifier(model, {"probability": 0.6})   # thresholds per score type are mandatory
report = analyze_extraction(payload, experimental_classifier=exp)
report.experimental.label       # "EXPERIMENTAL: unvalidated model output ... No accuracy has been established ..."
report.experimental.findings    # each marked experimental=True, listed apart from report.findings
```
Thresholds must be explicit, within [0, 1], and cover the model's score type (`probability` for Logistic
Regression, `margin_softmax` for the Linear SVM); otherwise `PipelineConfigError` is raised. Enabling the
experiment changes nothing in `rules`, `findings` or `aggregated` (tested). The threshold values you pick are not
validated by this project; they are your experimental setting.

### Pipeline limitations

- With only extension data, most rules stay inconclusive (typically 0 or 1 of 5 reach a conclusion), because cart,
  price-stage and prompt signals are not extracted and cost/commitment are unavailable. That is the honest
  outcome, not a clean bill of health, and it is not a measure of detector quality.
- Nothing here has been validated against real shopping sites at scale or against ground truth. The detector is
  not production-ready, and no output states or implies that a page violates any rule or law. CCPA references
  remain category names taken from the project synopsis and are unverified against the official text.
- Accept/decline pairs still have to be designated by the caller; it is open who does that in a real flow.

## Local analysis service and the Analyze page button (Stage 5D)

The popup's **Analyze page** button reads the current tab, sends the extracted signals to a service **running on
your own computer**, and shows the Stage 5C result: for each rule, `triggered`, `not_triggered` or
`insufficient_signals`, with evidence, missing information and the element ids involved. The classifier is
disabled. Nothing is stored or logged, and no page data goes anywhere except `http://127.0.0.1:8000`.

### Run the demo (macOS)

1. **Start the service** (leave the terminal open):
   ```bash
   cd /Users/tahaseenkhan/Desktop/dark-pattern-detector
   source .venv/bin/activate
   PYTHONPATH=backend python -m app.serve
   ```
   Check it, and check that it listens on loopback only:
   ```bash
   curl http://127.0.0.1:8000/health
   lsof -nP -iTCP:8000 -sTCP:LISTEN          # must show 127.0.0.1:8000, never *:8000
   ```
2. **Load or reload the extension.** Open `chrome://extensions`, turn on **Developer mode**, click **Load unpacked**
   and choose the `extension/` folder. If it was already loaded, click its reload icon (the manifest changed).
3. **Use it.** Open an ordinary `http(s)` page, click the extension icon (pin it from the puzzle-piece menu), read
   the disclosure, then click **Analyze page**. **Extract signals only** shows the local preview without sending anything.

Expect many `insufficient_signals`: the extension cannot yet supply costs, cart contents, price stages or prompt
history, and it does not know which buttons accept or decline. That is an honest "cannot tell", not a clean result.
Stop the service with Ctrl+C.

### API contract

`POST http://127.0.0.1:8000/analyze`, `Content-Type: application/json`, body at most **1 MiB**:

```json
{"extraction": { "...the extension's JSON, schema 0.1.x..." }, "pair_hints": [{"pair_id": "popup", "accept_element_id": "e29", "decline_element_id": "e30"}]}
```
`pair_hints` is optional (the popup sends none yet). The 200 response is the Stage 5C `AnalysisReport` unchanged.
Errors are `{"error": {"code": "...", "message": "..."}}` and never echo request content:

| Status | `code` | Cause |
|---|---|---|
| 400 | `invalid_json` / `invalid_request` | body is not valid JSON, or has a bad `Content-Length` |
| 403 | `forbidden` | client is not loopback, `Host` is not `127.0.0.1`/`localhost`, or `Origin` is a web page (only `chrome-extension://...` and the configured local origins pass) |
| 413 | `payload_too_large` | body over 1 048 576 bytes (checked from `Content-Length` and again while streaming) |
| 415 | `unsupported_media_type` | not `application/json` |
| 422 | `invalid_request` / `invalid_extraction` / `invalid_pair_hints` | envelope, extraction schema or pair designations rejected |
| 500 | `internal_error` | unexpected failure (generic message; only the exception type is logged) |

Interactive docs: http://127.0.0.1:8000/docs.

### Privacy and security design

- **Sent only on click.** The only call site is the Analyze click handler; a test enforces this, and a real-Chrome
  check confirms zero requests before the click and after **Extract signals only**.
- **What is sent:** the extraction JSON (URL without query/fragment, title, and up to 300 elements with visible text
  of at most 200 characters, colours, sizes, positions). Form-field values are never read.
- **Local only.** The service refuses to start on any host but `127.0.0.1` (`DPD_HOST` is validated), the launcher
  fixes the host, and `/analyze` additionally rejects non-loopback clients, foreign `Host` headers (DNS-rebinding
  defence) and web-page `Origin`s. The extension's one host permission is `http://127.0.0.1:8000/*`; CORS is
  unchanged (no wildcard) and not needed for the extension. Any browser extension holding that permission could
  call the service, as with any local server.
- **Nothing persisted or logged.** No page text, request body or finding is written to disk or to logs; uvicorn's
  access log is off; error responses omit request content. A failing request logs only the exception type.
- **Classifier disabled.** `/analyze` never runs a model and never returns experimental output.
- **Untrusted text.** The popup writes everything from the page and the service with `textContent`, never `innerHTML`.

### Troubleshooting

| What you see | Likely cause and fix |
|---|---|
| "Could not reach the local analysis service ... nothing was sent" | The service is not running: start it (step 1). If it fails with "address already in use", something else owns port 8000 (`lsof -nP -iTCP:8000`). The extension only permits port 8000, so keep `DPD_PORT=8000`. |
| "did not answer in time" | The service is stuck or overloaded; the popup waits 10 s. Restart it. |
| "rejected the request (HTTP 403, forbidden)" | The request did not look local (proxy, VPN tool, or a different `Origin`/`Host`). Use the service directly on `127.0.0.1`. |
| "rejected ... (HTTP 422, invalid_extraction)" | The popup and backend schema versions differ. Reload the extension and restart the service from the same checkout. |
| "larger than the 1 MiB limit" | The extraction is too big to send; nothing was sent. The extractor normally stays far below this. |
| "response was not a valid analysis report" | Something other than this service answered on port 8000, or the versions differ. |
| "Could not read this page" | `chrome://` pages, the Web Store and some PDFs cannot be read. Try an ordinary web page. |
| Service refuses to start: "DPD_HOST must be 127.0.0.1" | Remove `DPD_HOST` from `.env`/the environment; non-loopback binding is intentionally impossible. |
| Every rule shows `insufficient_signals` | Expected with today's signals; see "Pipeline limitations" above. |

### Limits of Stage 5D

- Only rule-based checks are shown; with extension data alone most rules stay inconclusive. Nothing here is a legal
  finding, a measure of accuracy, or evidence that a page is fine or in breach.
- The popup cannot designate accept/decline pairs yet, so II-001 stays inconclusive from the UI (the API accepts
  `pair_hints`). Highlighting elements on the page is not implemented.
- The real toolbar click (and Chrome's `activeTab` grant) cannot be automated, so tests stub `chrome.tabs.query` and
  `chrome.scripting.executeScript` and run everything else for real; please do one manual run on a live page.
- The service is single-user and local. It is not hardened or intended to be exposed to any network.

## Setup (macOS, Python 3.11+)

```bash
cd /Users/tahaseenkhan/Desktop/dark-pattern-detector
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Run the backend

```bash
source .venv/bin/activate
PYTHONPATH=backend python -m app.serve      # 127.0.0.1:8000 only; the command used with the extension
```
For development with auto-reload you can instead run
`uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000`. Never use `--host 0.0.0.0`.

Check it: `curl http://127.0.0.1:8000/health`
Interactive docs: http://127.0.0.1:8000/docs

## Run the tests

```bash
source .venv/bin/activate
pytest -v                     # everything: backend, extension lint, and the real-Chrome checks
pytest backend/tests/test_rules_*.py -v     # rule engine incl. the unknown-handling sweeps
pytest backend/tests/test_pipeline.py backend/tests/test_signals_*.py -v   # mapping + pipeline + CLI
pytest backend/tests/test_baselines.py -v   # one file
node extension/test/extractor_check.mjs      # extractor + popup + contract-drift check in headless Chrome
node extension/test/extension_load_check.mjs # unpacked extension: permissions and CSP in real Chrome
node extension/test/analyze_client_check.mjs # popup network client + view model (Node only)
node extension/test/extension_analyze_check.mjs [shot.png]  # REAL backend + REAL extension end to end (needs port 8000 free)
```
