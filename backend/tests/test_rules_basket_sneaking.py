import pytest
from pydantic import ValidationError

from app.rules import PageSignals, RuleConfig, RuleStatus
from app.rules.basket_sneaking import PreselectedCostlyOption, UnrequestedCartLine

CFG = RuleConfig()
BS1, BS2 = PreselectedCostlyOption(), UnrequestedCartLine()


def opts(*items):
    return PageSignals(options=[dict(element_id=f"o{i}", **o) for i, o in enumerate(items)])


def lines(*items):
    return PageSignals(cart_lines=[dict(line_id=f"l{i}", **o) for i, o in enumerate(items)])


# ---- BS-001
def test_bs1_triggers_on_preselected_paid_option():
    r = BS1.evaluate(opts(dict(label="Gift wrap", preselected=True, cost_amount=49.0)), CFG)
    assert r.status is RuleStatus.TRIGGERED and r.triggered
    assert r.rule_id == "BS-001" and r.category.value == "basket_sneaking"
    assert r.evidence[0].element_id == "o0"
    assert r.evidence[0].signals == {"preselected": True, "cost_amount": 49.0, "is_commitment": None}


def test_bs1_triggers_on_preselected_commitment_without_price():
    r = BS1.evaluate(opts(dict(preselected=True, is_commitment=True)), CFG)
    assert r.status is RuleStatus.TRIGGERED


def test_bs1_not_triggered_when_not_preselected():
    r = BS1.evaluate(opts(dict(preselected=False, cost_amount=49.0)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED and not r.evidence


def test_bs1_not_triggered_for_preselected_free_option():
    r = BS1.evaluate(opts(dict(preselected=True, cost_amount=0.0, is_commitment=False)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_bs1_boundary_cost_threshold():
    at = BS1.evaluate(opts(dict(preselected=True, cost_amount=0.01, is_commitment=False)), CFG)
    below = BS1.evaluate(opts(dict(preselected=True, cost_amount=0.0099, is_commitment=False)), CFG)
    assert at.status is RuleStatus.TRIGGERED
    assert below.status is RuleStatus.NOT_TRIGGERED


def test_bs1_threshold_is_configurable():
    cfg = RuleConfig(bs_min_cost_amount=50)
    r = BS1.evaluate(opts(dict(preselected=True, cost_amount=49.0, is_commitment=False)), cfg)
    assert r.status is RuleStatus.NOT_TRIGGERED


@pytest.mark.parametrize("signals", [PageSignals(), PageSignals(options=[])])
def test_bs1_missing_or_empty_options_is_insufficient(signals):
    r = BS1.evaluate(signals, CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("options",) and not r.evidence


def test_bs1_unknown_preselected_is_not_evidence():
    r = BS1.evaluate(opts(dict(preselected=None, cost_amount=49.0)), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("options[0].preselected",)


def test_bs1_preselected_with_unknown_consequence_is_insufficient():
    r = BS1.evaluate(opts(dict(preselected=True)), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("options[0].cost_amount_or_is_commitment",)


@pytest.mark.parametrize(
    "cost, commitment, missing",
    [
        (None, False, "options[0].cost_amount"),  # an unknown cost could still be a charge
        (0.0, None, "options[0].is_commitment"),  # an unknown commitment could still apply
        (0.0099, None, "options[0].is_commitment"),
        (None, None, "options[0].cost_amount_or_is_commitment"),
    ],
)
def test_bs1_partial_knowledge_without_a_positive_signal_is_insufficient_not_negative(cost, commitment, missing):
    r = BS1.evaluate(opts(dict(preselected=True, cost_amount=cost, is_commitment=commitment)), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence
    assert r.missing_signals == (missing,)


@pytest.mark.parametrize("cost, commitment", [(None, True), (49.0, None), (0.0, True), (49.0, False)])
def test_bs1_a_known_positive_signal_triggers_even_if_the_other_is_unknown(cost, commitment):
    assert BS1.evaluate(opts(dict(preselected=True, cost_amount=cost, is_commitment=commitment)), CFG).triggered


def test_bs1_not_preselected_needs_no_cost_knowledge():
    r = BS1.evaluate(opts(dict(preselected=False, cost_amount=None, is_commitment=None)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_bs1_evidence_kept_alongside_missing():
    r = BS1.evaluate(opts(dict(preselected=True, cost_amount=10), dict(preselected=None)), CFG)
    assert r.status is RuleStatus.TRIGGERED and len(r.evidence) == 1
    assert r.missing_signals == ("options[1].preselected",)


# ---- BS-002
def test_bs2_triggers_on_unrequested_paid_line():
    r = BS2.evaluate(lines(dict(label="Insurance", added_by_user=False, amount=99.0)), CFG)
    assert r.status is RuleStatus.TRIGGERED and r.rule_id == "BS-002"
    assert r.evidence[0].signals == {"added_by_user": False, "amount": 99.0}


def test_bs2_not_triggered_for_user_added_line():
    r = BS2.evaluate(lines(dict(added_by_user=True, amount=99.0)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_bs2_free_unrequested_line_not_triggered():
    r = BS2.evaluate(lines(dict(added_by_user=False, amount=0.0)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_bs2_boundary():
    assert BS2.evaluate(lines(dict(added_by_user=False, amount=0.01)), CFG).triggered
    assert not BS2.evaluate(lines(dict(added_by_user=False, amount=0.0099)), CFG).triggered


def test_bs2_unknown_origin_is_insufficient_not_evidence():
    r = BS2.evaluate(lines(dict(added_by_user=None, amount=99.0)), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("cart_lines[0].added_by_user",)


def test_bs2_unknown_origin_of_free_line_is_ignorable():
    r = BS2.evaluate(lines(dict(added_by_user=None, amount=0.0)), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_bs2_unrequested_with_unknown_amount_is_insufficient():
    r = BS2.evaluate(lines(dict(added_by_user=False)), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("cart_lines[0].amount",)


def test_bs2_missing_cart_lines():
    assert BS2.evaluate(PageSignals(), CFG).status is RuleStatus.INSUFFICIENT_SIGNALS


# ---- shared
def test_repeatable():
    s = opts(dict(preselected=True, cost_amount=5.0), dict(preselected=None))
    assert BS1.evaluate(s, CFG) == BS1.evaluate(s, CFG)


def test_input_validation_rejects_bad_values():
    with pytest.raises(ValidationError):
        PageSignals(options=[dict(element_id="a", cost_amount=-1)])
    with pytest.raises(ValidationError):
        PageSignals(options=[dict(element_id="a", cost_amount=float("nan"))])
    with pytest.raises(ValidationError):
        PageSignals(options=[dict(element_id="", preselected=True)])
    with pytest.raises(ValidationError):
        PageSignals(options=[dict(element_id="a", surprise_field=1)])
