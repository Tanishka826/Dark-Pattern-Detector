"""Input signals. Every field the rules depend on is optional: None means 'not observed / unknown'."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Stage = Literal["product", "cart", "checkout", "payment"]
STAGE_ORDER: dict[str, int] = {"product": 0, "cart": 1, "checkout": 2, "payment": 3}
ChargeKind = Literal["item", "shipping", "fee", "tax", "discount", "other"]

_ID = Field(min_length=1, max_length=200)
_LABEL = Field(default=None, max_length=500)
_MAX_ITEMS = 500


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OptionControl(_Strict):
    """A user-operable option (checkbox, toggle, ...) as first rendered, before any user interaction."""

    element_id: str = _ID
    label: str | None = _LABEL
    preselected: bool | None = None
    cost_amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    is_commitment: bool | None = None


class CartLine(_Strict):
    line_id: str = _ID
    label: str | None = _LABEL
    added_by_user: bool | None = None
    amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ControlVisual(_Strict):
    element_id: str = _ID
    label: str | None = _LABEL
    contrast_ratio: float | None = Field(default=None, ge=1, le=21, allow_inf_nan=False)  # WCAG text/background
    width_px: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    height_px: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    font_weight: int | None = Field(default=None, ge=1, le=1000)


class ControlPair(_Strict):
    pair_id: str = _ID
    accept: ControlVisual
    decline: ControlVisual


class PriceComponent(_Strict):
    key: str = _ID  # stable identifier for the same charge across stages
    label: str | None = _LABEL
    amount: float = Field(ge=0, allow_inf_nan=False)
    kind: ChargeKind | None = None
    mandatory: bool | None = None


class PriceObservation(_Strict):
    """Complete listing of price lines visible at one stage of the purchase flow."""

    stage: Stage
    components: list[PriceComponent] = Field(max_length=_MAX_ITEMS)


class PromptEvent(_Strict):
    prompt_key: str = _ID
    kind: Literal["modal", "banner", "popup", "notification_request", "other"] | None = None
    event: Literal["shown", "dismissed", "accepted"]
    timestamp_ms: int = Field(ge=0)
    user_initiated: bool | None = None  # True if the user's own action caused a 'shown' event


class PageSignals(_Strict):
    options: list[OptionControl] | None = Field(default=None, max_length=_MAX_ITEMS)
    cart_lines: list[CartLine] | None = Field(default=None, max_length=_MAX_ITEMS)
    control_pairs: list[ControlPair] | None = Field(default=None, max_length=_MAX_ITEMS)
    price_observations: list[PriceObservation] | None = Field(default=None, max_length=len(STAGE_ORDER))
    prompt_events: list[PromptEvent] | None = Field(default=None, max_length=5000)

    @model_validator(mode="after")
    def _unique_stages(self) -> "PageSignals":
        if self.price_observations:
            stages = [o.stage for o in self.price_observations]
            if len(set(stages)) != len(stages):
                raise ValueError("price_observations must contain at most one observation per stage")
        return self
