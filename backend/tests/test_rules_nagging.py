import random

import pytest
from pydantic import ValidationError

from app.rules import PageSignals, RuleConfig, RuleStatus
from app.rules.nagging import RepeatedPromptAfterDismissal

RULE = RepeatedPromptAfterDismissal()
CFG = RuleConfig()  # window 600s, min_shown 3, min_reshown 2


def ev(event, t, key="newsletter", user_initiated=False):
    return dict(prompt_key=key, event=event, timestamp_ms=t, user_initiated=user_initiated)


def sig(*events):
    return PageSignals(prompt_events=list(events))


NAG = [ev("shown", 0), ev("dismissed", 1_000), ev("shown", 60_000), ev("dismissed", 61_000), ev("shown", 120_000)]


def test_triggers_on_repeated_reshow_after_dismissal():
    r = RULE.evaluate(sig(*NAG), CFG)
    assert r.status is RuleStatus.TRIGGERED and r.rule_id == "NG-001"
    s = r.evidence[0].signals
    assert r.evidence[0].element_id == "newsletter"
    assert (s["shown_count"], s["reshown_after_dismissal_count"]) == (3, 2)
    assert (s["window_start_ms"], s["window_end_ms"]) == (0, 120_000)


def test_repeated_shows_without_dismissal_not_triggered():
    r = RULE.evaluate(sig(ev("shown", 0), ev("shown", 1000), ev("shown", 2000)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_single_reshow_below_threshold():
    r = RULE.evaluate(sig(ev("shown", 0), ev("dismissed", 1), ev("shown", 2)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_window_boundary_inclusive():
    def run(last):
        return RULE.evaluate(
            sig(ev("shown", 0), ev("dismissed", 1), ev("shown", 100_000), ev("dismissed", 100_001), ev("shown", last)), CFG
        )

    assert run(600_000).triggered  # exactly window_seconds
    assert not run(600_001).triggered  # 1 ms outside


def test_min_shown_boundary_configurable():
    cfg = RuleConfig(ng_min_shown=4, ng_min_reshown_after_dismissal=2)
    assert not RULE.evaluate(sig(*NAG), cfg).triggered
    assert RULE.evaluate(sig(*NAG, ev("dismissed", 121_000), ev("shown", 130_000)), cfg).triggered


def test_different_prompts_are_not_combined():
    events = [
        ev("shown", 0, "a"), ev("dismissed", 1, "a"), ev("shown", 2, "b"), ev("dismissed", 3, "b"),
        ev("shown", 4, "a"), ev("dismissed", 5, "a"), ev("shown", 6, "b"),
    ]
    assert RULE.evaluate(sig(*events), CFG).status is RuleStatus.NOT_TRIGGERED


def test_user_initiated_shows_are_not_nagging():
    events = [dict(e, user_initiated=True) if e["event"] == "shown" else e for e in NAG]
    assert RULE.evaluate(sig(*events), CFG).status is RuleStatus.NOT_TRIGGERED


def test_acceptance_ends_the_sequence():
    events = [ev("shown", 0), ev("dismissed", 1), ev("shown", 2), ev("accepted", 3), ev("shown", 4),
              ev("dismissed", 5), ev("shown", 6)]
    assert RULE.evaluate(sig(*events), CFG).status is RuleStatus.NOT_TRIGGERED


def test_unknown_origin_is_not_evidence_but_flagged_as_insufficient():
    events = [dict(e, user_initiated=None) if e["event"] == "shown" else e for e in NAG]
    r = RULE.evaluate(sig(*events), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence
    assert r.missing_signals == tuple(f"prompt_events[{i}].user_initiated" for i in (0, 2, 4))


def test_unknown_origin_that_cannot_matter_does_not_block_negative():
    events = [ev("shown", 0, user_initiated=None), ev("shown", 10)]
    assert RULE.evaluate(sig(*events), CFG).status is RuleStatus.NOT_TRIGGERED


@pytest.mark.parametrize(
    "signals",
    [PageSignals(), PageSignals(prompt_events=[]), sig(ev("dismissed", 0))],
)
def test_missing_events_insufficient(signals):
    r = RULE.evaluate(signals, CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and r.missing_signals


def test_order_of_input_does_not_change_result():
    shuffled = list(NAG)
    random.Random(7).shuffle(shuffled)
    assert RULE.evaluate(sig(*shuffled), CFG) == RULE.evaluate(sig(*NAG), CFG)


def test_same_timestamp_ties_use_input_order():
    r = RULE.evaluate(sig(ev("shown", 0), ev("dismissed", 0), ev("shown", 0), ev("dismissed", 0), ev("shown", 0)), CFG)
    assert r.triggered


def test_repeatable():
    assert RULE.evaluate(sig(*NAG), CFG) == RULE.evaluate(sig(*NAG), CFG)


def test_validation():
    with pytest.raises(ValidationError):
        sig(dict(prompt_key="a", event="exploded", timestamp_ms=0))
    with pytest.raises(ValidationError):
        sig(ev("shown", -1))
    with pytest.raises(ValidationError):
        RuleConfig(ng_min_shown=3, ng_min_reshown_after_dismissal=3)
