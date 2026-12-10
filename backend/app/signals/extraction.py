"""Typed, validated model of the JSON produced by extension/content/extractor.js (schema 0.1.x).

Validation is strict about types (no "true" -> True coercion) so a malformed payload is rejected rather than
silently reinterpreted. Unknown extra fields are ignored so the extension can add fields without breaking this
side; missing or wrongly typed known fields are errors.
"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SUPPORTED_SCHEMA_PREFIX = "0.1."
MAX_ELEMENTS = 1000

Kind = Literal["dialog", "banner", "checkbox", "radio", "button", "label", "link"]


class ExtractionError(ValueError):
    """The extraction payload is malformed, unsupported, or internally inconsistent."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, strict=True)


class ExtractedState(_Model):
    checked: bool | None = None
    preselected: bool | None = None
    changed_since_load: bool | None = None
    disabled: bool | None = None
    required: bool | None = None


class ExtractedStyle(_Model):
    color: str | None = None
    background_color: str | None = None
    background_source: str | None = None
    font_weight: int | None = Field(default=None, ge=1, le=1000)
    font_size_px: float | None = Field(default=None, ge=0)
    contrast_ratio: float | None = Field(default=None, ge=1, le=21)
    opacity: float | None = Field(default=None, ge=0, le=1)


class ExtractedRect(_Model):
    x: float
    y: float
    width: float = Field(ge=0)
    height: float = Field(ge=0)


class ExtractedElement(_Model):
    id: str = Field(pattern=r"^e[1-9][0-9]*$", max_length=20)
    kind: Kind
    tag: str = Field(max_length=40)
    role: str | None = None
    text: str = Field(max_length=1000)
    text_truncated: bool = False
    aria_label: str | None = Field(default=None, max_length=1000)
    label_text: str | None = Field(default=None, max_length=1000)
    control_name: str | None = Field(default=None, max_length=200)
    state: ExtractedState
    style: ExtractedStyle
    style_measured_on: str | None = None
    rect: ExtractedRect
    in_viewport: bool | None = None
    depth: int = Field(ge=0)
    parent_id: str | None = None


class ExtractedPage(_Model):
    url: str = Field(max_length=2000)
    title: str = Field(default="", max_length=500)


class ExtractedStats(_Model):
    truncated: bool = False
    candidates_scanned: int = Field(default=0, ge=0)


class ExtractionResult(_Model):
    schema_version: str
    extracted_at: str = Field(max_length=64)
    page: ExtractedPage
    stats: ExtractedStats = ExtractedStats()
    elements: list[ExtractedElement] = Field(max_length=MAX_ELEMENTS)

    @model_validator(mode="after")
    def _consistent(self) -> "ExtractionResult":
        if not self.schema_version.startswith(SUPPORTED_SCHEMA_PREFIX):
            raise ValueError(
                f"unsupported schema_version {self.schema_version!r}; this mapper supports {SUPPORTED_SCHEMA_PREFIX}x"
            )
        ids = [e.id for e in self.elements]
        if len(set(ids)) != len(ids):
            raise ValueError("element ids must be unique within one extraction")
        known = set(ids)
        for e in self.elements:
            if e.parent_id is not None and (e.parent_id not in known or e.parent_id == e.id):
                raise ValueError(f"element {e.id} has parent_id {e.parent_id!r} that is not another element of this extraction")
        return self


def parse_extraction(payload: Any) -> ExtractionResult:
    """Validate a decoded JSON payload; every failure is reported as ExtractionError."""
    if isinstance(payload, ExtractionResult):
        return payload
    if not isinstance(payload, dict):
        raise ExtractionError(f"extraction payload must be a JSON object, got {type(payload).__name__}")
    try:
        return ExtractionResult.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "payload"
        raise ExtractionError(f"invalid extraction payload at {where}: {first['msg']} ({exc.error_count()} error(s))") from exc
