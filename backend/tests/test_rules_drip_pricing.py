import pytest
from pydantic import ValidationError

from app.rules import PageSignals, RuleConfig, RuleStatus
from app.rules.drip_pricing import LateMandatoryCharge

RULE = LateMandatoryCharge()
CFG = RuleConfig()

ITEM = dict(key="item", amount=1000.0, kind="item", mandatory=True)


def obs(stage, *components):
    return dict(stage=stage, components=list(components))


def fee(key="convenience_fee", amount=49.0, kind="fee", mandatory=True, **kw):
    return dict(key=key, amount=amount, kind=kind, mandatory=mandatory, **kw)


def sig(*observations):
    return PageSignals(price_observations=list(observations))


def test_triggers_on_mandatory_fee_first_seen_at_checkout():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", ITEM, fee(label="Convenience fee"))), CFG)
    assert r.status is RuleStatus.TRIGGERED and r.rule_id == "DP-001"
    e = r.evidence[0]
    assert e.element_id == "convenience_fee"
    assert e.signals["first_seen_stage"] == "checkout" and e.signals["amount"] == 49.0
    assert e.signals["absent_from_stages"] == ["product"]


def test_not_triggered_when_charge_disclosed_on_product_page():
    r = RULE.evaluate(sig(obs("product", ITEM, fee()), obs("checkout", ITEM, fee())), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_key_matching_is_case_and_whitespace_insensitive():
    r = RULE.evaluate(sig(obs("product", ITEM, fee(key="Convenience  Fee")), obs("checkout", fee(key="convenience fee"))), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_charge_first_seen_at_cart_stage_is_not_late_by_default():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("cart", ITEM, fee()), obs("checkout", ITEM, fee())), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_charge_shown_at_cart_and_flagged_if_cart_is_configured_late():
    cfg = RuleConfig(dp_late_stages={"cart", "checkout", "payment"})
    r = RULE.evaluate(sig(obs("product", ITEM), obs("cart", ITEM, fee())), cfg)
    assert r.triggered and r.evidence[0].signals["first_seen_stage"] == "cart"


def test_charge_first_at_payment_stage_when_checkout_observed_without_it():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", ITEM), obs("payment", ITEM, fee())), CFG)
    assert r.triggered and r.evidence[0].signals["first_seen_stage"] == "payment"
    assert r.evidence[0].signals["absent_from_stages"] == ["product", "checkout"]


def test_not_reported_twice_across_late_stages():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", fee()), obs("payment", fee())), CFG)
    assert len(r.evidence) == 1


def test_optional_charge_ignored():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", ITEM, fee(mandatory=False))), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


def test_tax_ignored_by_default_but_configurable():
    s = sig(obs("product", ITEM), obs("checkout", ITEM, fee(key="gst", kind="tax")))
    assert RULE.evaluate(s, CFG).status is RuleStatus.NOT_TRIGGERED
    assert RULE.evaluate(s, RuleConfig(dp_considered_kinds={"tax"})).triggered


def test_amount_boundary():
    at = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", fee(amount=0.01))), CFG)
    below = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", fee(amount=0.0099))), CFG)
    assert at.triggered and below.status is RuleStatus.NOT_TRIGGERED


def test_unknown_mandatory_flag_is_not_evidence():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", fee(mandatory=None))), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence
    assert r.missing_signals == ("price_observations[stage=checkout].components[0].mandatory",)


def test_unknown_kind_is_not_evidence():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", fee(kind=None))), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("price_observations[stage=checkout].components[0].kind",)


def test_zero_amount_unknown_flag_is_ignorable():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", fee(amount=0, mandatory=None))), CFG)
    assert r.status is RuleStatus.NOT_TRIGGERED


@pytest.mark.parametrize(
    "signals",
    [
        PageSignals(),
        PageSignals(price_observations=[]),
        sig(obs("checkout", fee())),  # no product baseline
        sig(obs("product", ITEM)),  # no late stage
        sig(obs("product", ITEM), obs("cart", ITEM, fee())),  # still no late stage
    ],
)
def test_missing_baseline_or_late_stage_is_insufficient(signals):
    r = RULE.evaluate(signals, CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence and r.missing_signals


def test_duplicate_stage_rejected():
    with pytest.raises(ValidationError):
        sig(obs("product", ITEM), obs("product", ITEM))


def test_config_rejects_product_as_late_stage():
    with pytest.raises(ValidationError):
        RuleConfig(dp_late_stages={"product"})


def test_repeatable():
    s = sig(obs("product", ITEM), obs("checkout", fee(), fee(key="handling", amount=20)))
    assert RULE.evaluate(s, CFG) == RULE.evaluate(s, CFG)
    assert [e.element_id for e in RULE.evaluate(s, CFG).evidence] == ["convenience_fee", "handling"]


# ---- empty listings are unusable observations, never evidence of absence
def test_empty_product_listing_cannot_be_a_baseline():
    r = RULE.evaluate(sig(obs("product"), obs("checkout", fee())), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence
    assert r.missing_signals == ("price_observations[stage=product].components",)


def test_empty_late_listing_is_not_read_as_no_late_charges():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout")), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == ("price_observations[stage=checkout].components",)


def test_empty_intermediate_listing_makes_the_first_seen_stage_unknowable():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("cart"), obs("checkout", ITEM, fee())), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS and not r.evidence
    assert r.missing_signals == ("price_observations[stage=cart].components",)


def test_empty_listings_for_both_product_and_late_stage():
    r = RULE.evaluate(sig(obs("product"), obs("checkout")), CFG)
    assert r.status is RuleStatus.INSUFFICIENT_SIGNALS
    assert r.missing_signals == (
        "price_observations[stage=product].components",
        "price_observations[stage=checkout].components",
    )


def test_missing_paths_are_not_duplicated_across_late_stages():
    r = RULE.evaluate(sig(obs("product"), obs("checkout", ITEM), obs("payment", ITEM)), CFG)
    assert r.missing_signals.count("price_observations[stage=product].components") == 1


def test_evidence_from_a_usable_late_stage_survives_an_unusable_one():
    r = RULE.evaluate(sig(obs("product", ITEM), obs("checkout", ITEM, fee()), obs("payment")), CFG)
    assert r.triggered and [e.element_id for e in r.evidence] == ["convenience_fee"]
    assert r.missing_signals == ("price_observations[stage=payment].components",)
