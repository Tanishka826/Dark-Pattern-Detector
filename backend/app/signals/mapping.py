"""Explicit mapping from extension signals to the Stage 3 rule-engine inputs (PageSignals).

Principles
  * Only what the extension actually observed is mapped. Anything it cannot know stays None / "unavailable";
    nothing is parsed out of free text and no default is substituted for a missing value.
  * The extension's element ids (e1, e2, ...) are carried through unchanged as OptionControl.element_id,
    ControlVisual.element_id and ElementPrediction ids, so reports can be traced back to page elements.
  * Control pairs (accept/decline) are never guessed from wording or appearance; the caller must designate them.

Ids are only meaningful within the one extraction they came from (see MappingResult.source).
"""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rules.models import ControlPair, ControlVisual, OptionControl, PageSignals
from app.signals.extraction import ExtractedElement, ExtractionResult, parse_extraction

PAIRABLE_KINDS = ("button", "link")
OPTION_KINDS = ("checkbox",)  # "radio" only when MappingConfig.include_radios is set

FieldStatus = Literal["mapped", "none_observed", "not_available", "needs_designation"]
_NOT_EXTRACTED = "The extension does not extract this signal (needs data beyond a single page snapshot)."


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class MappingConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # A radio group always has a selected member, so a pre-selected radio is not by itself an unrequested
    # addition. Off by default; turn on only after deciding how radio groups should be treated.
    include_radios: bool = False


class PairHint(BaseModel):
    """Caller-supplied designation of which extracted control accepts and which declines."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pair_id: str = Field(min_length=1, max_length=200)
    accept_element_id: str = Field(min_length=1, max_length=20)
    decline_element_id: str = Field(min_length=1, max_length=20)


class FieldMapping(_Frozen):
    field: str
    status: FieldStatus
    count: int = 0
    reason: str


class OptionNote(_Frozen):
    """Per-option record of which values were observed and which are unknown."""

    element_id: str
    label_source: Literal["label_text", "text", "aria_label", "none"]
    preselected: Literal["observed", "unknown"]
    preselected_reason: str
    cost_amount: Literal["unavailable"] = "unavailable"
    is_commitment: Literal["unavailable"] = "unavailable"


class PairRecord(_Frozen):
    pair_id: str
    accept_element_id: str
    decline_element_id: str


class SourceRef(_Frozen):
    schema_version: str
    extracted_at: str
    page_url: str
    element_count: int
    extraction_truncated: bool


class MappingResult(_Frozen):
    source: SourceRef
    signals: PageSignals
    fields: tuple[FieldMapping, ...]
    option_notes: tuple[OptionNote, ...] = ()
    pairs: tuple[PairRecord, ...] = ()
    warnings: tuple[str, ...] = ()
    element_kinds: dict[str, str] = Field(default_factory=dict)  # every extracted id -> kind

    def element_ids_for(self, subject_kind: str, subject_id: str | None) -> tuple[str, ...]:
        """Extension element ids behind an aggregated finding's subject (for highlighting/reporting).

        "element" subjects are extension ids; a "control_pair" maps to (accept, decline). Cart lines, price
        components, prompts and page-level subjects are not page elements and return ().
        """
        if subject_id is None:
            return ()
        if subject_kind == "element":
            return (subject_id,) if subject_id in self.element_kinds else ()
        if subject_kind == "control_pair":
            for p in self.pairs:
                if p.pair_id == subject_id:
                    return (p.accept_element_id, p.decline_element_id)
        return ()

    def resolve_signal_path(self, path: str) -> str | None:
        """Turn a rule `missing_signals` path such as 'options[2].cost_amount_or_is_commitment' into the element id
        (or pair id) it refers to, since those paths use list positions."""
        m = re.match(r"^(options|control_pairs)\[(\d+)\]", path)
        if not m:
            return None
        items = self.signals.options if m.group(1) == "options" else self.signals.control_pairs
        idx = int(m.group(2))
        if items is None or idx >= len(items):
            return None
        return items[idx].element_id if m.group(1) == "options" else items[idx].pair_id


def _label(el: ExtractedElement) -> tuple[str | None, str]:
    for source, value in (("label_text", el.label_text), ("text", el.text), ("aria_label", el.aria_label)):
        if value and value.strip():
            return value[:500], source
    return None, "none"


def _preselected(el: ExtractedElement) -> tuple[bool | None, str]:
    """True/False only when the page's own markup settles it; otherwise None (unknown)."""
    s = el.state
    if el.tag != "input":
        return None, "custom (ARIA) control: no markup default is observable"
    if s.preselected is True:
        return True, "page markup marks the control checked"
    if s.preselected is False:
        if s.checked is False:
            return False, "markup does not check it and it is currently unchecked"
        return None, "currently checked but markup does not: set by a script or by the user, not distinguishable"
    return None, "preselected state was not reported"


def _visual(el: ExtractedElement) -> ControlVisual:
    label, _ = _label(el)
    r = el.rect
    return ControlVisual(
        element_id=el.id,
        label=label,
        contrast_ratio=el.style.contrast_ratio,
        width_px=r.width if r.width > 0 else None,
        height_px=r.height if r.height > 0 else None,
        font_weight=el.style.font_weight,
    )


def map_extraction(
    extraction: ExtractionResult | dict,
    pair_hints: list[PairHint] | None = None,
    config: MappingConfig | None = None,
) -> MappingResult:
    """Map one extraction into PageSignals. Raises ExtractionError for malformed input and ValueError for
    pair hints that do not refer to usable elements of this extraction."""
    cfg = config or MappingConfig()
    ex = parse_extraction(extraction)
    by_id = {e.id: e for e in ex.elements}
    warnings: list[str] = []
    if ex.stats.truncated:
        warnings.append("The extraction was truncated by a limit, so some candidate elements are not present.")

    # ---- options (BS-001) ---------------------------------------------------------------------------------
    kinds = OPTION_KINDS + (("radio",) if cfg.include_radios else ())
    options: list[OptionControl] = []
    notes: list[OptionNote] = []
    for el in ex.elements:
        if el.kind not in kinds:
            continue
        label, label_source = _label(el)
        pre, reason = _preselected(el)
        options.append(OptionControl(element_id=el.id, label=label, preselected=pre))
        notes.append(
            OptionNote(
                element_id=el.id,
                label_source=label_source,
                preselected="observed" if pre is not None else "unknown",
                preselected_reason=reason,
            )
        )
    skipped_radios = 0 if cfg.include_radios else sum(1 for e in ex.elements if e.kind == "radio")
    if skipped_radios:
        warnings.append(f"{skipped_radios} radio control(s) were not mapped as options (MappingConfig.include_radios is off).")
    if options:
        warnings.append(
            "cost_amount and is_commitment are not extracted, so pre-selected options will report "
            "insufficient_signals in rule BS-001 until a cost source exists."
        )

    # ---- control pairs (II-001) ---------------------------------------------------------------------------
    pairs: list[ControlPair] = []
    records: list[PairRecord] = []
    seen_pairs: set[str] = set()
    for hint in pair_hints or []:
        if hint.pair_id in seen_pairs:
            raise ValueError(f"duplicate pair_id {hint.pair_id!r}")
        seen_pairs.add(hint.pair_id)
        if hint.accept_element_id == hint.decline_element_id:
            raise ValueError(f"pair {hint.pair_id!r}: accept and decline must be different elements")
        resolved = []
        for role, eid in (("accept", hint.accept_element_id), ("decline", hint.decline_element_id)):
            el = by_id.get(eid)
            if el is None:
                raise ValueError(f"pair {hint.pair_id!r}: {role} element {eid!r} is not in this extraction")
            if el.kind not in PAIRABLE_KINDS:
                raise ValueError(f"pair {hint.pair_id!r}: {role} element {eid!r} is a {el.kind}, expected one of {PAIRABLE_KINDS}")
            resolved.append(el)
        pairs.append(ControlPair(pair_id=hint.pair_id, accept=_visual(resolved[0]), decline=_visual(resolved[1])))
        records.append(PairRecord(pair_id=hint.pair_id, accept_element_id=hint.accept_element_id, decline_element_id=hint.decline_element_id))

    signals = PageSignals(options=options or None, control_pairs=pairs or None)

    fields = (
        FieldMapping(
            field="options",
            status="mapped" if options else "none_observed",
            count=len(options),
            reason=(
                "Checkboxes/switches mapped; preselected is set only where page markup settles it."
                if options
                else "No checkbox/switch elements were present in the extraction."
                + (" The extraction was truncated, so this is not conclusive." if ex.stats.truncated else "")
            ),
        ),
        FieldMapping(field="cart_lines", status="not_available", reason=_NOT_EXTRACTED),
        FieldMapping(
            field="control_pairs",
            status="mapped" if pairs else "needs_designation",
            count=len(pairs),
            reason=(
                "Built from caller-designated accept/decline elements using their observed style values."
                if pairs
                else "Accept/decline controls are never inferred from wording or appearance; supply PairHint entries."
            ),
        ),
        FieldMapping(field="price_observations", status="not_available", reason=_NOT_EXTRACTED),
        FieldMapping(field="prompt_events", status="not_available", reason=_NOT_EXTRACTED),
    )
    return MappingResult(
        source=SourceRef(
            schema_version=ex.schema_version,
            extracted_at=ex.extracted_at,
            page_url=ex.page.url,
            element_count=len(ex.elements),
            extraction_truncated=ex.stats.truncated,
        ),
        signals=signals,
        fields=fields,
        option_notes=tuple(notes),
        pairs=tuple(records),
        warnings=tuple(warnings),
        element_kinds={e.id: e.kind for e in ex.elements},
    )


def classifier_inputs(extraction: ExtractionResult | dict) -> list[tuple[str, str]]:
    """(element_id, text) pairs for the text classifier, using the same ids as the mapping.

    Checkboxes/radios use their label text. Elements with no text are skipped. Text may have been truncated
    at extraction time. No filtering by kind or relevance is applied here.
    """
    ex = parse_extraction(extraction)
    out: list[tuple[str, str]] = []
    for el in ex.elements:
        text = (el.label_text if el.kind in ("checkbox", "radio") else el.text) or el.text
        if text and text.strip():
            out.append((el.id, text))
    return out
