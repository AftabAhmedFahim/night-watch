"""Compiler unit tests. Provider calls are always mocked."""
import asyncio
import json

import pytest

from app.rules import compiler
from app.rules.compiler import CompileError, parse_outcome, validate_condition


@pytest.mark.parametrize(("text", "expected"), [
    ("approve it with no fraud reason and keep checking the rest", ("APPROVE", "NONE", False, False)),
    ("hold it for the analysts as mule activity, and keep checking the rest", ("HOLD", "MULE_ACTIVITY", False, False)),
    ("decline it as an account takeover, freeze the account, and don't check any further rules", ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("decline it as a social engineering scam and keep checking the rest", ("DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False)),
    ("hold it as card testing and keep checking the rest", ("HOLD", "CARD_TESTING", False, False)),
    ("approve it as a dormant reactivation and keep checking the rest", ("APPROVE", "DORMANT_REACTIVATION", False, False)),
])
def test_outcome_phrases(text, expected):
    assert parse_outcome(text) == expected


@pytest.mark.parametrize("condition", [
    {"fact": "f.failed_logins_50m", "op": "gte", "value": 2},
    {"fact": "f.failed_25m", "op": "bad", "value": 2},
    {"fact": "f.failed_25m", "op": "gte", "value": True},
    {"fact": "f.failed_25m", "op": "in", "value": 1},
    {"fact": "event.memo", "op": "contains_any", "value": ["gift", 1]},
    {"fact": "event.customer.unknown", "op": "eq", "value": "x"},
])
def test_validator_rejects_traps(condition):
    assert validate_condition(condition)


def test_validator_handles_literals_and_undefined_fact():
    text = 'If memo contains any of these, ignoring case: "gift", "Invest", then approve it with no fraud reason and keep checking the rest.'
    assert not validate_condition({"fact": "event.memo", "op": "contains_any", "value": ["gift", "Invest"]}, text)
    assert not validate_condition({"fact": "undefined:failed_logins_50m", "op": "gte", "value": 2})


def test_validator_requires_all_numbers_from_text():
    text = "If failed logins are 2 or more in 45 minutes, approve it with no fraud reason and keep checking the rest."
    errors = validate_condition({"fact": "f.failed_logins_45m", "op": "gte", "value": 1}, text)
    assert any("2" in error for error in errors)


def test_validator_limits_depth_and_accepts_empty_group():
    nested = {"all": [{"all": [{"all": [{"all": [{"all": [{"all": []}]}]}]}]}]}
    assert validate_condition(nested)
    assert not validate_condition({"all": []})


def test_outcome_requires_each_fixed_part_once():
    with pytest.raises(CompileError):
        parse_outcome("decline it as card testing")


def test_night_zero_rules_compile_and_cache(monkeypatch):
    compiler._RULE_CACHE.clear()
    compiler._RULESET_CACHE.clear()
    calls = []
    r1 = "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
    r2 = "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."
    whens = [
        {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": True}, {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
        {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
    ]

    async def fake_complete(prompt, timeout):
        calls.append(prompt)
        return json.dumps({"conditions": [
            {"i": i, "when": when, "decision": "DECLINE" if i == 0 else "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": i == 0, "stop": i == 0}
            for i, when in enumerate(whens)
        ]})

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    ruleset = {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": r1},
        {"id": "R-ATO-03", "priority": 20, "enabled": True, "text": r2},
        {"id": "disabled", "priority": 1, "enabled": False, "text": "approve it with no fraud reason and keep checking the rest"},
    ]}
    compiled = asyncio.run(compiler.compile_ruleset(ruleset))
    assert [rule.when for rule in compiled.rules] == whens
    assert [rule.id for rule in compiled.rules] == ["R-ATO-02", "R-ATO-03"]
    asyncio.run(compiler.compile_ruleset(ruleset))
    assert len(calls) == 1


def test_llm_outcome_disagreement_retries_then_fails(monkeypatch):
    compiler._RULE_CACHE.clear()
    compiler._RULESET_CACHE.clear()
    calls = 0

    async def fake_complete(prompt, timeout):
        nonlocal calls
        calls += 1
        return json.dumps({"conditions": [{"i": 0, "when": {"all": []}, "decision": "HOLD", "reason": "NONE", "freeze": False, "stop": False}]})

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    ruleset = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "x", "priority": 1, "enabled": True, "text": "approve it with no fraud reason and keep checking the rest"}]}
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset))
    assert calls == 2
