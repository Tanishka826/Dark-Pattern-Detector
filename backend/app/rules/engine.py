from typing import Sequence

from app.rules.base import Rule
from app.rules.basket_sneaking import PreselectedCostlyOption, UnrequestedCartLine
from app.rules.config import RuleConfig
from app.rules.drip_pricing import LateMandatoryCharge
from app.rules.interface_interference import DeEmphasisedDeclineOption
from app.rules.models import PageSignals
from app.rules.nagging import RepeatedPromptAfterDismissal
from app.rules.results import RuleReport

RULE_ENGINE_VERSION = "0.1.0"


def default_rules() -> tuple[Rule, ...]:
    return (
        PreselectedCostlyOption(),
        UnrequestedCartLine(),
        DeEmphasisedDeclineOption(),
        LateMandatoryCharge(),
        RepeatedPromptAfterDismissal(),
    )


class RuleEngine:
    """Runs every rule over a PageSignals object. Pure and deterministic: same input, same report."""

    def __init__(self, config: RuleConfig | None = None, rules: Sequence[Rule] | None = None):
        self.config = config or RuleConfig()
        self.rules = tuple(rules) if rules is not None else default_rules()
        ids = [r.rule_id for r in self.rules]
        if len(set(ids)) != len(ids):
            raise ValueError(f"duplicate rule ids: {ids}")

    def evaluate(self, signals: PageSignals) -> RuleReport:
        return RuleReport(
            engine_version=RULE_ENGINE_VERSION,
            results=tuple(rule.evaluate(signals, self.config) for rule in self.rules),
        )
