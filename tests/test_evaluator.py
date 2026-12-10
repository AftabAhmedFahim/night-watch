from app.rules.evaluator import eval_condition
from app.types import MISSING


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
