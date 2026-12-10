"""Shared enums, the CCPA category reference, and the standing disclaimer."""
from enum import Enum

from pydantic import BaseModel, ConfigDict

DISCLAIMER = (
    "Potential signal derived only from the structured inputs supplied. It is not a legal determination: "
    "it does not establish that any provision was violated, and the absence of a signal does not "
    "establish compliance."
)


class RuleCategory(str, Enum):
    BASKET_SNEAKING = "basket_sneaking"
    INTERFACE_INTERFERENCE = "interface_interference"
    DRIP_PRICING = "drip_pricing"
    NAGGING = "nagging"


class RuleStatus(str, Enum):
    TRIGGERED = "triggered"
    NOT_TRIGGERED = "not_triggered"
    # Inputs were missing or ambiguous in a way that could change the outcome. Never evidence of a pattern.
    INSUFFICIENT_SIGNALS = "insufficient_signals"


class CcpaReference(BaseModel):
    model_config = ConfigDict(frozen=True)

    category_name: str
    instrument: str = "Guidelines for Prevention and Regulation of Dark Patterns, 2023 (Annexure I)"
    basis: str
    verified_against_official_text: bool = False


_BASIS = (
    "Category name taken from the project synopsis (Section 2 list of Annexure I patterns; Section 8, "
    "Table 2). Rule logic follows the synopsis description in Section 9.5, not the wording of the "
    "Guidelines, which has not been checked. No provision text is quoted."
)

CCPA_REFERENCES: dict[RuleCategory, CcpaReference] = {
    RuleCategory.BASKET_SNEAKING: CcpaReference(category_name="Basket sneaking", basis=_BASIS),
    RuleCategory.INTERFACE_INTERFERENCE: CcpaReference(category_name="Interface interference", basis=_BASIS),
    RuleCategory.DRIP_PRICING: CcpaReference(category_name="Drip pricing", basis=_BASIS),
    RuleCategory.NAGGING: CcpaReference(category_name="Nagging", basis=_BASIS),
}
