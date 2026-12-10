from app.rules.base import Rule
from app.rules.config import RuleConfig
from app.rules.models import ControlPair
from app.rules.results import Evidence
from app.rules.taxonomy import RuleCategory, RuleStatus


def _indicators(pair: ControlPair, cfg: RuleConfig) -> dict[str, dict]:
    a, d = pair.accept, pair.decline
    out: dict[str, dict] = {}

    met = None
    if a.contrast_ratio is not None and d.contrast_ratio is not None:
        met = d.contrast_ratio <= cfg.ii_contrast_ratio_max * a.contrast_ratio
    out["contrast"] = {"met": met, "accept": a.contrast_ratio, "decline": d.contrast_ratio,
                       "rule": f"decline <= {cfg.ii_contrast_ratio_max} x accept"}

    met = area_a = area_d = None
    if None not in (a.width_px, a.height_px, d.width_px, d.height_px):
        area_a, area_d = a.width_px * a.height_px, d.width_px * d.height_px
        met = area_d <= cfg.ii_area_ratio_max * area_a
    out["size"] = {"met": met, "accept_area_px2": area_a, "decline_area_px2": area_d,
                   "rule": f"decline area <= {cfg.ii_area_ratio_max} x accept area"}

    met = None
    if a.font_weight is not None and d.font_weight is not None:
        met = a.font_weight - d.font_weight >= cfg.ii_font_weight_gap_min
    out["font_weight"] = {"met": met, "accept": a.font_weight, "decline": d.font_weight,
                          "rule": f"accept - decline >= {cfg.ii_font_weight_gap_min}"}
    return out


class DeEmphasisedDeclineOption(Rule):
    """II-001: the decline option is markedly less prominent than the paired accept option."""

    rule_id = "II-001"
    category = RuleCategory.INTERFACE_INTERFERENCE
    title = "De-emphasised decline option"

    def evaluate(self, signals, config: RuleConfig):
        th = {
            "contrast_ratio_max": config.ii_contrast_ratio_max,
            "area_ratio_max": config.ii_area_ratio_max,
            "font_weight_gap_min": config.ii_font_weight_gap_min,
            "min_indicators": config.ii_min_indicators,
        }
        if not signals.control_pairs:
            return self._insufficient("No accept/decline control pairs were supplied.", th, ["control_pairs"])

        evidence: list[Evidence] = []
        missing: list[str] = []
        for i, pair in enumerate(signals.control_pairs):
            ind = _indicators(pair, config)
            met = sum(1 for v in ind.values() if v["met"] is True)
            unknown = [k for k, v in ind.items() if v["met"] is None]
            if met >= config.ii_min_indicators:
                evidence.append(
                    Evidence(
                        element_id=pair.pair_id,
                        description=(
                            f"Decline control {pair.decline.label or pair.decline.element_id!r} is less prominent "
                            f"than accept control {pair.accept.label or pair.accept.element_id!r} on "
                            f"{met} of 3 measured indicators."
                        ),
                        signals={"indicators": ind, "indicators_met": met},
                    )
                )
            elif met + len(unknown) >= config.ii_min_indicators:
                missing.extend(f"control_pairs[{i}].{k}" for k in unknown)

        if evidence:
            return self._result(
                RuleStatus.TRIGGERED,
                f"{len(evidence)} decline control(s) were markedly less prominent than their accept counterpart "
                "by the configured visual measures. Visual measures cannot show intent.",
                th,
                evidence,
                missing,
            )
        if missing:
            return self._insufficient("Some control pairs lacked the visual measurements needed.", th, missing)
        return self._result(
            RuleStatus.NOT_TRIGGERED,
            "No assessed decline control was de-emphasised by the configured visual measures.",
            th,
        )
