from typing import Any

from pydantic import BaseModel, ConfigDict

from app.rules.taxonomy import DISCLAIMER, CcpaReference, RuleCategory, RuleStatus


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    element_id: str | None
    description: str
    signals: dict[str, Any]


class RuleResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    category: RuleCategory
    title: str
    status: RuleStatus
    explanation: str
    evidence: tuple[Evidence, ...] = ()
    missing_signals: tuple[str, ...] = ()
    thresholds: dict[str, Any]
    ccpa_reference: CcpaReference
    disclaimer: str = DISCLAIMER

    @property
    def triggered(self) -> bool:
        return self.status is RuleStatus.TRIGGERED


class RuleReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    engine_version: str
    results: tuple[RuleResult, ...]
    disclaimer: str = DISCLAIMER

    @property
    def triggered_rule_ids(self) -> list[str]:
        return [r.rule_id for r in self.results if r.triggered]
