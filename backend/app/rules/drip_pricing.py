from app.rules.base import Rule
from app.rules.config import RuleConfig
from app.rules.models import STAGE_ORDER
from app.rules.results import Evidence
from app.rules.taxonomy import RuleCategory, RuleStatus


def _norm(key: str) -> str:
    return " ".join(key.casefold().split())


class LateMandatoryCharge(Rule):
    """DP-001: a mandatory charge first appears at a late stage and was not shown at earlier observed stages."""

    rule_id = "DP-001"
    category = RuleCategory.DRIP_PRICING
    title = "Mandatory charge first shown late in the purchase flow"

    def evaluate(self, signals, config: RuleConfig):
        th = {
            "considered_kinds": sorted(config.dp_considered_kinds),
            "min_amount": config.dp_min_amount,
            "late_stages": sorted(config.dp_late_stages, key=STAGE_ORDER.__getitem__),
        }
        obs = {o.stage: o for o in (signals.price_observations or [])}
        if "product" not in obs:
            return self._insufficient(
                "No product-stage price listing was supplied as a baseline.", th, ["price_observations[stage=product]"]
            )
        late = [s for s in sorted(obs, key=STAGE_ORDER.__getitem__) if s in config.dp_late_stages]
        if not late:
            return self._insufficient(
                "No price listing from a late stage was supplied.", th, ["price_observations[stage=late]"]
            )

        evidence: list[Evidence] = []
        missing: list[str] = []
        for stage in late:
            earlier_stages = sorted((s for s in obs if STAGE_ORDER[s] < STAGE_ORDER[stage]), key=STAGE_ORDER.__getitem__)
            # A listing with no price lines is an unusable observation (e.g. a failed extraction), not proof
            # that nothing was shown. It can neither establish a baseline nor show a charge was absent.
            empty = [s for s in (*earlier_stages, stage) if not obs[s].components]
            if empty:
                missing.extend(f"price_observations[stage={s}].components" for s in empty)
                continue
            earlier_keys = {_norm(c.key) for s in earlier_stages for c in obs[s].components}
            for i, comp in enumerate(obs[stage].components):
                if _norm(comp.key) in earlier_keys or comp.amount < config.dp_min_amount:
                    continue
                if comp.mandatory is False:
                    continue
                if comp.kind is not None and comp.kind not in config.dp_considered_kinds:
                    continue
                if comp.mandatory is True and comp.kind is not None:
                    evidence.append(
                        Evidence(
                            element_id=comp.key,
                            description=(
                                f"Mandatory {comp.kind} charge {comp.label or comp.key!r} first appears at the "
                                f"{stage} stage."
                            ),
                            signals={
                                "first_seen_stage": stage,
                                "amount": comp.amount,
                                "kind": comp.kind,
                                "mandatory": True,
                                "absent_from_stages": earlier_stages,
                            },
                        )
                    )
                else:
                    if comp.mandatory is None:
                        missing.append(f"price_observations[stage={stage}].components[{i}].mandatory")
                    if comp.kind is None:
                        missing.append(f"price_observations[stage={stage}].components[{i}].kind")

        missing = list(dict.fromkeys(missing))
        if evidence:
            total = round(sum(e.signals["amount"] for e in evidence), 2)
            return self._result(
                RuleStatus.TRIGGERED,
                f"{len(evidence)} mandatory charge(s) totalling {total} were first shown at a late stage of the flow "
                "and were absent from the earlier observed stages. Whether this was adequately disclosed elsewhere "
                "is not known from these signals.",
                th,
                evidence,
                missing,
            )
        if missing:
            return self._insufficient("Some late-stage charges could not be classified as mandatory.", th, missing)
        return self._result(
            RuleStatus.NOT_TRIGGERED,
            "No qualifying mandatory charge first appeared at a late stage in the supplied listings.",
            th,
        )
