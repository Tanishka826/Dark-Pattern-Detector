"""Permanent guard: unknown or unavailable evidence must never be read as negative evidence.

For every combination of known and unknown (None) inputs of a rule, with `resolutions` meaning every way of
replacing the unknowns by a known value:
  * NOT_TRIGGERED is allowed only if no resolution would have triggered the rule;
  * TRIGGERED is allowed only if every resolution triggers it (evidence must not depend on unknowns);
  * with nothing unknown the rule must reach a conclusion (never INSUFFICIENT_SIGNALS).
"""
from itertools import product

import pytest

from app.rules import PageSignals, RuleConfig, RuleStatus
from app.rules.basket_sneaking import PreselectedCostlyOption, UnrequestedCartLine
from app.rules.drip_pricing import LateMandatoryCharge
from app.rules.interface_interference import DeEmphasisedDeclineOption
from app.rules.nagging import RepeatedPromptAfterDismissal

CFG = RuleConfig()
T, N_T = RuleStatus.TRIGGERED, RuleStatus.NOT_TRIGGERED
INSUFFICIENT = RuleStatus.INSUFFICIENT_SIGNALS


def check_rule(rule, build, domains: dict[str, list]):
    """domains: field -> known values to consider; None (unknown) is added for every field."""
    names = list(domains)
    checked = 0
    for combo in product(*[[None, *domains[n]] for n in names]):
        given = dict(zip(names, combo))
        actual = rule.evaluate(build(**given), CFG).status
        resolutions = product(*[domains[n] if given[n] is None else [given[n]] for n in names])
        outcomes = {rule.evaluate(build(**dict(zip(names, r))), CFG).status for r in resolutions}
        unknown = [n for n in names if given[n] is None]
        where = f"{rule.rule_id} {given}"
        if actual is N_T:
            assert T not in outcomes, f"{where}: not_triggered although filling in {unknown} could trigger"
        if actual is T:
            assert outcomes == {T}, f"{where}: triggered on evidence that depends on unknown {unknown}"
        if not unknown:
            assert actual in (T, N_T), f"{where}: fully known input should reach a conclusion, got {actual}"
        checked += 1
    return checked


def test_bs1_preselected_cost_commitment():
    n = check_rule(
        PreselectedCostlyOption(),
        lambda preselected, cost, commitment: PageSignals(
            options=[dict(element_id="o", preselected=preselected, cost_amount=cost, is_commitment=commitment)]
        ),
        {"preselected": [True, False], "cost": [0.0, 5.0], "commitment": [True, False]},
    )
    assert n == 27


def test_bs2_added_by_user_amount():
    n = check_rule(
        UnrequestedCartLine(),
        lambda added, amount: PageSignals(cart_lines=[dict(line_id="l", added_by_user=added, amount=amount)]),
        {"added": [True, False], "amount": [0.0, 5.0]},
    )
    assert n == 9


def _ii_signals(contrast, size, weight):
    decline = {}
    if contrast is not None:
        decline["contrast_ratio"] = 2 if contrast == "met" else 8
    if size is not None:
        decline.update(width_px=60, height_px=20) if size == "met" else decline.update(width_px=200, height_px=50)
    if weight is not None:
        decline["font_weight"] = 400 if weight == "met" else 700
    accept = dict(element_id="a", contrast_ratio=8, width_px=200, height_px=50, font_weight=700)
    return PageSignals(control_pairs=[dict(pair_id="p", accept=accept, decline=dict(element_id="d", **decline))])


def test_ii1_each_visual_indicator():
    n = check_rule(
        DeEmphasisedDeclineOption(),
        _ii_signals,
        {"contrast": ["met", "not"], "size": ["met", "not"], "weight": ["met", "not"]},
    )
    assert n == 27


@pytest.mark.parametrize("min_indicators", [1, 2, 3])
def test_ii1_sweep_holds_for_every_configured_indicator_count(min_indicators):
    cfg = RuleConfig(ii_min_indicators=min_indicators)
    rule = DeEmphasisedDeclineOption()
    for combo in product([None, "met", "not"], repeat=3):
        actual = rule.evaluate(_ii_signals(*combo), cfg).status
        outcomes = {
            rule.evaluate(_ii_signals(*r), cfg).status
            for r in product(*[["met", "not"] if c is None else [c] for c in combo])
        }
        if actual is N_T:
            assert T not in outcomes, (min_indicators, combo)
        if actual is T:
            assert outcomes == {T}, (min_indicators, combo)


ITEM = dict(key="item", amount=1000, kind="item", mandatory=True)


def _dp_signals(mandatory, kind, amount):
    charge = dict(key="fee", amount=amount, mandatory=mandatory)
    if kind is not None:
        charge["kind"] = kind
    return PageSignals(
        price_observations=[
            dict(stage="product", components=[ITEM]),
            dict(stage="checkout", components=[ITEM, charge]),
        ]
    )


def test_dp1_mandatory_and_kind():
    rule = LateMandatoryCharge()
    # `amount` is a required number (never unknown), so it is held fixed in the sweep and varied separately.
    for amount in (0.0, 49.0):
        n = check_rule(
            rule,
            lambda mandatory, kind: _dp_signals(mandatory, kind, amount),
            {"mandatory": [True, False], "kind": ["fee", "tax", "item", "shipping", "other"]},
        )
        assert n == 18


def test_ng1_user_initiated_per_shown_event():
    def build(a, b, c):
        ev = lambda e, t, u=None: dict(prompt_key="p", event=e, timestamp_ms=t, user_initiated=u)
        return PageSignals(
            prompt_events=[ev("shown", 0, a), ev("dismissed", 1), ev("shown", 2, b), ev("dismissed", 3), ev("shown", 4, c)]
        )

    n = check_rule(RepeatedPromptAfterDismissal(), build, {"a": [True, False], "b": [True, False], "c": [True, False]})
    assert n == 27


def test_no_input_at_all_is_never_a_conclusion():
    from app.rules import RuleEngine

    report = RuleEngine().evaluate(PageSignals())
    assert {r.status for r in report.results} == {INSUFFICIENT}
