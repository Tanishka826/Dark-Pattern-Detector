"""Aggregation policy. Every value here is PROVISIONAL: the synopsis (Section 9.6) fixes the behaviour in
words but specifies no numbers, so nothing below has been tuned or validated."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.ml.labels import NO_PATTERN


class AggregationConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Classifier labels meaning "no dark pattern". Such predictions never become findings.
    benign_labels: frozenset[str] = frozenset({NO_PATTERN})

    # Optional label -> category mapping so a classifier label can be matched with a rule category.
    # Empty by default: classifier labels stay in their own vocabulary and are never assumed equal to rule
    # categories (the Stage 2 label set is an illustrative placeholder, not a verified CCPA mapping).
    label_to_category: dict[str, str] = Field(default_factory=dict)

    # Per-score-type minimum for reporting a classifier prediction (synopsis 9.4: threshold to be tuned on a
    # validation set). Empty = nothing suppressed. Thresholds are per score_type because a "probability" and a
    # "margin_softmax" score are not on the same scale. A score equal to the threshold is kept.
    min_score_by_type: dict[str, float] = Field(default_factory=dict)

    # "prefer_rules": synopsis 9.6, structural rule result supersedes a classifier result of a different
    # category on the same element (the classifier finding is kept, marked superseded).
    # "keep_all": report both and mark them as conflicting.
    conflict_policy: Literal["prefer_rules", "keep_all"] = "prefer_rules"

    @field_validator("min_score_by_type")
    @classmethod
    def _thresholds_in_unit_interval(cls, v: dict[str, float]) -> dict[str, float]:
        for k, t in v.items():
            if not 0.0 <= t <= 1.0:
                raise ValueError(f"threshold for {k!r} must be in [0, 1], got {t}")
        return v
