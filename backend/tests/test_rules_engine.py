import json

import pytest

from app.ml.baselines import SklearnTextClassifier  # noqa: F401  (rules must work alongside, not depend on, ML)
from app.rules import DISCLAIMER, RULE_ENGINE_VERSION, PageSignals, RuleConfig, RuleEngine, RuleStatus, default_rules
from app.rules.taxonomy import CCPA_REFERENCES, RuleCategory

FULL = PageSignals(
    options=[dict(element_id="gift", label="Gift wrap", preselected=True, cost_amount=49)],
    cart_lines=[dict(line_id="ins", added_by_user=False, amount=99)],
    control_pairs=[
        dict(
            pair_id="popup",
            accept=dict(element_id="y", contrast_ratio=8, width_px=200, height_px=50, font_weight=700),
            decline=dict(element_id="n", contrast_ratio=2, width_px=60, height_px=20, font_weight=400),
        )
    ],
    price_observations=[
        dict(stage="product", components=[dict(key="item", amount=1000, kind="item", mandatory=True)]),
        dict(stage="checkout", components=[dict(key="fee", amount=40, kind="fee", mandatory=True)]),
    ],
    prompt_events=[
        dict(prompt_key="p", event=e, timestamp_ms=t, user_initiated=False)
        for e, t in [("shown", 0), ("dismissed", 1), ("shown", 2), ("dismissed", 3), ("shown", 4)]
    ],
)


def test_all_rules_trigger_on_full_positive_input():
    report = RuleEngine().evaluate(FULL)
    assert report.triggered_rule_ids == ["BS-001", "BS-002", "II-001", "DP-001", "NG-001"]
    assert report.engine_version == RULE_ENGINE_VERSION


def test_empty_input_yields_only_insufficient_never_triggered():
    report = RuleEngine().evaluate(PageSignals())
    assert report.triggered_rule_ids == []
    assert {r.status for r in report.results} == {RuleStatus.INSUFFICIENT_SIGNALS}
    assert all(r.missing_signals for r in report.results)


def test_every_result_has_required_fields():
    for r in RuleEngine().evaluate(FULL).results:
        assert r.rule_id and r.title and r.explanation
        assert r.category in RuleCategory
        assert r.thresholds
        assert r.evidence  # all triggered here
        assert r.ccpa_reference == CCPA_REFERENCES[r.category]
        assert r.disclaimer == DISCLAIMER


def test_rule_ids_are_stable_and_unique():
    ids = [r.rule_id for r in default_rules()]
    assert ids == ["BS-001", "BS-002", "II-001", "DP-001", "NG-001"]
    with pytest.raises(ValueError, match="duplicate"):
        RuleEngine(rules=[default_rules()[0], default_rules()[0]])


def test_ccpa_mapping_is_flagged_unverified_and_has_no_quotations():
    for ref in CCPA_REFERENCES.values():
        assert ref.verified_against_official_text is False
        assert "synopsis" in ref.basis
    assert set(CCPA_REFERENCES) == set(RuleCategory)


def test_output_makes_no_legal_conclusions():
    banned = ("illegal", "unlawful", "violates", "violation of", "non-compliant", "is compliant", "guilty")
    for r in RuleEngine().evaluate(FULL).results:
        text = (r.explanation + " ".join(e.description for e in r.evidence)).lower()
        assert not any(b in text for b in banned), r.rule_id
    assert "not a legal determination" in DISCLAIMER


def test_report_is_deterministic_and_json_serialisable():
    a = RuleEngine().evaluate(FULL)
    b = RuleEngine().evaluate(FULL)
    assert a == b
    assert a.model_dump_json() == b.model_dump_json()
    parsed = json.loads(a.model_dump_json())
    assert parsed["results"][0]["status"] == "triggered"


def test_custom_config_is_applied():
    cfg = RuleConfig(bs_min_cost_amount=100)
    report = RuleEngine(config=cfg).evaluate(FULL)
    assert "BS-001" not in report.triggered_rule_ids and "BS-002" not in report.triggered_rule_ids
    assert report.results[0].thresholds["min_cost_amount"] == 100


def test_engine_does_not_mutate_input():
    before = FULL.model_dump()
    RuleEngine().evaluate(FULL)
    assert FULL.model_dump() == before
