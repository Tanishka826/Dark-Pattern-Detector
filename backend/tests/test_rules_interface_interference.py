import pytest

from app.rules import PageSignals, RuleConfig, RuleStatus
from app.rules.interface_interference import DeEmphasisedDeclineOption

RULE = DeEmphasisedDeclineOption()
CFG = RuleConfig()


def visual(**kw):
    return dict(element_id="x", **kw)


def pair(accept, decline, pid="p0"):
    return dict(pair_id=pid, accept=visual(**accept), decline=visual(**decline))


def sig(*pairs):
    return PageSignals(control_pairs=list(pairs))


FULL_ACCEPT = dict(contrast_ratio=8.0, width_px=200, height_px=50, font_weight=700)


def test_triggers_when_all_indicators_met():
    r = RULE.evaluate(sig(pair(FULL_ACCEPT, dict(contrast_ratio=2.0, width_px=80, height_px=20, font_weight=400))), CFG)
    assert r.status is RuleStatus.TRIGGERED and r.rule_id == "II-001"
    assert r.evidence[0].signals["indicators_met"] == 3
    assert r.evidence[0].element_id == "p0"


def test_triggers_with_exactly_min_indicators():
    # contrast and weight met, size not met
    r = RULE.evaluate(sig(pair(FULL_ACCEPT, dict(contrast_ratio=2.0, width_px=200, height_px=50, font_weight=400))), CFG)
    assert r.triggered and r.evidence[0].signals["indicators_met"] == 2


def test_not_triggered_with_one_indicator():
    r = RULE.evaluate(sig(pair(FULL_ACCEPT, dict(contrast_ratio=2.0, width_px=200, height_px=50, font_weight=700))), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED and not r.evidence


def test_not_triggered_for_equally_prominent_pair():
    r = RULE.evaluate(sig(pair(FULL_ACCEPT, FULL_ACCEPT)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_contrast_boundary_inclusive():
    # decline contrast exactly 0.5x accept (4.0 vs 8.0) counts; slightly above does not. Weight indicator is the 2nd.
    base = dict(width_px=200, height_px=50, font_weight=400)
    at = RULE.evaluate(sig(pair(FULL_ACCEPT, dict(contrast_ratio=4.0, **base))), CFG)
    over = RULE.evaluate(sig(pair(FULL_ACCEPT, dict(contrast_ratio=4.01, **base))), CFG)
    assert at.triggered and not over.triggered


def test_area_boundary_inclusive():
    # 100x50 = 5000 vs 200x50 = 10000 -> exactly 0.5; weight is the 2nd indicator; contrast equal (not met)
    acc = dict(contrast_ratio=8.0, width_px=200, height_px=50, font_weight=700)
    at = RULE.evaluate(sig(pair(acc, dict(contrast_ratio=8.0, width_px=100, height_px=50, font_weight=400))), CFG)
    over = RULE.evaluate(sig(pair(acc, dict(contrast_ratio=8.0, width_px=101, height_px=50, font_weight=400))), CFG)
    assert at.triggered and not over.triggered


def test_font_weight_boundary_inclusive():
    acc = dict(contrast_ratio=8.0, width_px=200, height_px=50, font_weight=700)
    dec = dict(contrast_ratio=2.0, width_px=200, height_px=50)
    assert RULE.evaluate(sig(pair(acc, dict(font_weight=400, **dec))), CFG).triggered  # gap 300
    assert not RULE.evaluate(sig(pair(acc, dict(font_weight=401, **dec))), CFG).triggered  # gap 299


def test_thresholds_configurable():
    strict = RuleConfig(ii_min_indicators=3)
    two_met = pair(FULL_ACCEPT, dict(contrast_ratio=2.0, width_px=200, height_px=50, font_weight=400))
    assert not RULE.evaluate(sig(two_met), strict).triggered


def test_missing_pairs():
    for s in (PageSignals(), PageSignals(control_pairs=[])):
        r = RULE.evaluate(s, CFG)
        assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and r.missing_signals == ("control_pairs",)


def test_missing_measurements_are_not_evidence():
    r = RULE.evaluate(sig(pair(dict(), dict())), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence
    assert set(r.missing_signals) == {f"control_pairs[0].{k}" for k in ("contrast", "size", "font_weight")}


def test_unknown_that_could_change_outcome_is_insufficient():
    # one indicator met, two unknown -> could reach 2
    r = RULE.evaluate(sig(pair(dict(contrast_ratio=8.0), dict(contrast_ratio=2.0))), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS


def test_unknown_that_cannot_change_outcome_is_ignored():
    # two indicators known and not met, one unknown -> max possible 1 < 2
    p = pair(dict(contrast_ratio=8.0, font_weight=700), dict(contrast_ratio=8.0, font_weight=700))
    assert RULE.evaluate(sig(p), CFG).status is RuleStatus.NOT_TRIGGERED


def test_one_triggered_pair_among_several():
    ok = pair(FULL_ACCEPT, FULL_ACCEPT, pid="ok")
    bad = pair(FULL_ACCEPT, dict(contrast_ratio=2.0, width_px=40, height_px=20, font_weight=400), pid="bad")
    r = RULE.evaluate(sig(ok, bad), CFG)
    assert r.triggered and [e.element_id for e in r.evidence] == ["bad"]


def test_repeatable():
    s = sig(pair(FULL_ACCEPT, dict(contrast_ratio=2.0, font_weight=400)))
    assert RULE.evaluate(s, CFG) == RULE.evaluate(s, CFG)


def test_invalid_measurements_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        sig(pair(dict(contrast_ratio=0.5), dict()))
    with pytest.raises(ValidationError):
        sig(pair(dict(width_px=0), dict()))
