"""Rule thresholds. Defaults are conservative heuristics chosen for this prototype.

They are NOT taken from the CCPA Guidelines and have NOT been empirically validated.
"""
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.rules.models import ChargeKind, Stage


class RuleConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # BS-001 / BS-002: an amount at or above this counts as "carrying a cost" (single currency assumed)
    bs_min_cost_amount: float = Field(default=0.01, gt=0)

    # II-001: decline option is de-emphasised relative to the accept option when at least
    # ii_min_indicators of the three indicators below hold.
    ii_contrast_ratio_max: float = Field(default=0.5, gt=0, le=1)  # decline contrast <= x * accept contrast
    ii_area_ratio_max: float = Field(default=0.5, gt=0, le=1)  # decline area <= x * accept area
    ii_font_weight_gap_min: int = Field(default=300, ge=1)  # accept weight - decline weight >= x
    ii_min_indicators: int = Field(default=2, ge=1, le=3)

    # DP-001
    dp_considered_kinds: frozenset[ChargeKind] = frozenset({"shipping", "fee", "other"})
    dp_min_amount: float = Field(default=0.01, gt=0)
    dp_late_stages: frozenset[Stage] = frozenset({"checkout", "payment"})

    # NG-001: >= ng_min_shown unprompted appearances of one prompt within ng_window_seconds, of which
    # >= ng_min_reshown_after_dismissal re-appeared after the user dismissed it.
    ng_window_seconds: int = Field(default=600, ge=1)
    ng_min_shown: int = Field(default=3, ge=2)
    ng_min_reshown_after_dismissal: int = Field(default=2, ge=1)

    @model_validator(mode="after")
    def _check(self) -> "RuleConfig":
        if "product" in self.dp_late_stages:
            raise ValueError("dp_late_stages must not include 'product' (the baseline stage)")
        if not self.dp_late_stages:
            raise ValueError("dp_late_stages must not be empty")
        if self.ng_min_reshown_after_dismissal > self.ng_min_shown - 1:
            raise ValueError("ng_min_reshown_after_dismissal cannot exceed ng_min_shown - 1")
        return self
