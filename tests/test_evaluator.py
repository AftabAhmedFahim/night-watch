import json
from pathlib import Path

from app.rules.evaluator import eval_condition, evaluate
from app.types import CompiledRule, CompiledRuleset, Event, MISSING, Session


def check(condition, value):
    return eval_condition(condition, lambda _: value)


def test_bool_is_not_an_integer():
    assert not check({"fact": "x", "op": "eq", "value": 1}, True)
    assert not check({"fact": "x", "op": "gte", "value": 1}, True)
    assert check({"fact": "x", "op": "eq", "value": True}, True)


def test_missing_neq_is_false_but_not_flips_it():
    leaf = {"fact": "x", "op": "neq", "value": 1}
    assert not check(leaf, MISSING)
    assert check({"not": leaf}, MISSING)
    assert check({"fact": "x", "op": "is_missing"}, None)


def test_empty_collections_follow_rule_language():
    assert not check({"fact": "x", "op": "in", "value": []}, 1)
    assert check({"fact": "x", "op": "not_in", "value": []}, 1)
    assert check({"all": []}, MISSING)
    assert not check({"any": []}, MISSING)


def test_contains_any_is_nfc_case_insensitive_substring():
    assert check({"fact": "x", "op": "contains_any", "value": ["invest"]}, "INVEST BONUS")
    assert check({"fact": "x", "op": "contains_any", "value": [""]}, "present")
    assert not check({"fact": "x", "op": "contains_any", "value": ["x"]}, 1)


def test_night_zero_seq_six_with_hand_compiled_r2_rules():
    night = json.loads((Path(__file__).parents[1] / "docs" / "Night_Watch_Night_0.json").read_text())
    events = [delivery["event"] for delivery in night["deliveries"]]
    current_body = next(body for body in events if body["seq"] == 6)
    history = [Event.from_body(body) for body in events if body["seq"] < 6]
    current = Event.from_body(current_body)

    rules = CompiledRuleset(
        version="R-2", default_decision="APPROVE", default_reason="NONE",
        rules=[
            CompiledRule(
                "R-ATO-02", 10, True,
                {"all": [
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                    {"fact": "counterparty.is_new", "op": "eq", "value": True},
                    {"any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]},
                ]},
                "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True,
            ),
            CompiledRule(
                "R-ATO-03", 20, True,
                {"all": [
                    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                ]},
                "HOLD", "ACCOUNT_TAKEOVER", stop=False,
            ),
        ],
    )
    result = evaluate(rules, current, Session("S-014", history=history))

    assert result.decision == "HOLD"
    assert result.reason_codes == ["ACCOUNT_TAKEOVER"]
    assert result.matched_rules == ["R-ATO-03"]
    assert result.facts == {
        "f.mins_since_sim_swap": 15,
        "counterparty.is_new": True,
        "f.out_count_10m": 0,
        "f.failed_logins_45m": 2,
    }
