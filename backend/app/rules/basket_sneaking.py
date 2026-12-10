from app.rules.base import Rule
from app.rules.config import RuleConfig
from app.rules.models import PageSignals
from app.rules.results import Evidence
from app.rules.taxonomy import RuleCategory, RuleStatus


class PreselectedCostlyOption(Rule):
    """BS-001: an option carrying a cost or commitment was already selected when the page first rendered."""

    rule_id = "BS-001"
    category = RuleCategory.BASKET_SNEAKING
    title = "Pre-selected option carrying a cost or commitment"

    def evaluate(self, signals: PageSignals, config: RuleConfig):
        th = {"min_cost_amount": config.bs_min_cost_amount}
        if not signals.options:
            return self._insufficient("No option controls were supplied.", th, ["options"])

        evidence: list[Evidence] = []
        missing: list[str] = []
        for i, opt in enumerate(signals.options):
            if opt.preselected is None:
                missing.append(f"options[{i}].preselected")
                continue
            if not opt.preselected:
                continue
            has_cost = opt.cost_amount is not None and opt.cost_amount >= config.bs_min_cost_amount
            has_commitment = opt.is_commitment is True
            if has_cost or has_commitment:
                evidence.append(
                    Evidence(
                        element_id=opt.element_id,
                        description=f"Option {opt.label or opt.element_id!r} was selected before any user interaction.",
                        signals={
                            "preselected": True,
                            "cost_amount": opt.cost_amount,
                            "is_commitment": opt.is_commitment,
                        },
                    )
                )
            elif opt.cost_amount is None and opt.is_commitment is None:
                missing.append(f"options[{i}].cost_amount_or_is_commitment")
            elif opt.cost_amount is None:
                missing.append(f"options[{i}].cost_amount")  # unknown cost could still be a charge
            elif opt.is_commitment is None:
                missing.append(f"options[{i}].is_commitment")  # unknown commitment could still apply

        if evidence:
            n = len(evidence)
            return self._result(
                RuleStatus.TRIGGERED,
                f"{n} option(s) carrying a cost or commitment were pre-selected at initial render. "
                "Pre-selection alone does not show the user lacked clear notice or consent.",
                th,
                evidence,
                missing,
            )
        if missing:
            return self._insufficient("Some options could not be assessed because signals were missing.", th, missing)
        return self._result(
            RuleStatus.NOT_TRIGGERED,
            "No assessed option carrying a cost or commitment was pre-selected.",
            th,
        )


class UnrequestedCartLine(Rule):
    """BS-002: a cart line with a cost is present although the user's own actions did not add it."""

    rule_id = "BS-002"
    category = RuleCategory.BASKET_SNEAKING
    title = "Cart line with a cost not added by the user"

    def evaluate(self, signals: PageSignals, config: RuleConfig):
        th = {"min_cost_amount": config.bs_min_cost_amount}
        if not signals.cart_lines:
            return self._insufficient("No cart lines were supplied.", th, ["cart_lines"])

        evidence: list[Evidence] = []
        missing: list[str] = []
        for i, line in enumerate(signals.cart_lines):
            if line.added_by_user is True:
                continue
            if line.added_by_user is None:
                # Only a gap if the line could matter, i.e. its cost is at/above the threshold or unknown.
                if line.amount is None or line.amount >= config.bs_min_cost_amount:
                    missing.append(f"cart_lines[{i}].added_by_user")
                continue
            if line.amount is None:
                missing.append(f"cart_lines[{i}].amount")
            elif line.amount >= config.bs_min_cost_amount:
                evidence.append(
                    Evidence(
                        element_id=line.line_id,
                        description=f"Cart line {line.label or line.line_id!r} was not added by a user action.",
                        signals={"added_by_user": False, "amount": line.amount},
                    )
                )

        if evidence:
            return self._result(
                RuleStatus.TRIGGERED,
                f"{len(evidence)} cart line(s) with a cost were present without a recorded user action adding them.",
                th,
                evidence,
                missing,
            )
        if missing:
            return self._insufficient("Some cart lines could not be assessed because signals were missing.", th, missing)
        return self._result(
            RuleStatus.NOT_TRIGGERED, "All assessed cart lines with a cost were added by the user.", th
        )
