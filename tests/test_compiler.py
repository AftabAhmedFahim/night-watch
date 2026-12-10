"""Compiler unit tests. Provider calls are always mocked."""
import asyncio
import json
import time

import pytest

from app.rules import compiler, llm
from app.rules.compiler import CompileError, parse_outcome, validate_condition

R1 = ("If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, "
      "and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing "
      "payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it "
      "as an account takeover, freeze the account, and don't check any further rules.")
R2 = ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 "
      "minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.")
W1 = {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": True},
              {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}
W2 = {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}
APPROVE = "approve it with no fraud reason and keep checking the rest"


@pytest.fixture(autouse=True)
def clean_state():
    compiler._reset_state()
    llm._cooldown.clear()
    yield


def ruleset(*texts, version="v"):
    return {"version": version, "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R{i}", "priority": i, "enabled": True, "text": t} for i, t in enumerate(texts)]}


def reply(*whens):
    return json.dumps({"conditions": [{"i": i, "when": w} for i, w in enumerate(whens)]})


# --- outcome ------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "expected"), [
    ("approve it with no fraud reason and keep checking the rest", ("APPROVE", "NONE", False, False)),
    ("hold it for the analysts as mule activity, and keep checking the rest", ("HOLD", "MULE_ACTIVITY", False, False)),
    ("decline it as an account takeover, freeze the account, and don't check any further rules", ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("decline it as a social engineering scam and keep checking the rest", ("DECLINE", "SOCIAL_ENGINEERING_SCAM", False, False)),
    ("hold it as card testing and keep checking the rest", ("HOLD", "CARD_TESTING", False, False)),
    ("approve it as a dormant reactivation and keep checking the rest", ("APPROVE", "DORMANT_REACTIVATION", False, False)),
    (R1, ("DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    (R2, ("HOLD", "ACCOUNT_TAKEOVER", False, False)),
    # outcome first, curly apostrophe, a quoted memo word that looks like an outcome word
    ('Decline it as mule activity and freeze the account when the memo contains any of these, ignoring case: "hold", '
     '"approve". Once that matches, don’t check any further rules.', ("DECLINE", "MULE_ACTIVITY", True, True)),
])
def test_outcome_phrases(text, expected):
    assert parse_outcome(text) == expected


@pytest.mark.parametrize("text", [
    "decline it as card testing",                                                     # no stop phrase
    "decline it or hold it as card testing and keep checking the rest",               # two decisions
    "hold it as card testing and as mule activity and keep checking the rest",        # two reasons
    "hold it as card testing, keep checking the rest and don't check any further rules",
])
def test_outcome_requires_each_fixed_part_once(text):
    with pytest.raises(CompileError):
        parse_outcome(text)


# --- validator ----------------------------------------------------------------------------------

@pytest.mark.parametrize("condition", [
    {"fact": "f.failed_logins_50m", "op": "gte", "value": 2},          # undefined window mapped to a fake keyword
    {"fact": "f.out_count_60m", "op": "gte", "value": 2},             # lookalike of f.out_cnt_60m
    {"fact": "f.failed_25m", "op": "bad", "value": 2},
    {"fact": "f.failed_25m", "op": "gte", "value": True},
    {"fact": "f.failed_25m", "op": "in", "value": 1},
    {"fact": "event.memo", "op": "contains_any", "value": ["gift", 1]},
    {"fact": "event.customer.unknown", "op": "eq", "value": "x"},
    {"fact": "event.amount", "op": "eq", "value": [1]},
    {"fact": "event.amount", "op": "eq"},
    {"fact": "undefined:counterparty.bank", "op": "neq", "value": "x"},  # seen live: a real field marked undefined
    {"fact": "undefined:out_count_10m", "op": "gte", "value": 1},
])
def test_validator_rejects_traps(condition):
    assert validate_condition(condition)


def test_validator_handles_literals_and_undefined_fact():
    text = 'If memo contains any of these, ignoring case: "gift", "Invest", then approve it with no fraud reason and keep checking the rest.'
    assert not validate_condition({"fact": "event.memo", "op": "contains_any", "value": ["gift", "Invest"]}, text)
    assert validate_condition({"fact": "event.memo", "op": "contains_any", "value": ["gift", "invest"]}, text)
    assert not validate_condition({"fact": "undefined:failed_logins_50m", "op": "gte", "value": 2})
    text = "If failed logins are 2 or more in the 50 minutes before this event, " + APPROVE
    assert not validate_condition({"fact": "undefined:failed_logins_50m", "op": "gte", "value": 2}, text)


def test_validator_requires_all_numbers_from_text():
    text = "If failed logins are 2 or more in the 45 minutes before this event, approve it with no fraud reason and keep checking the rest."
    errors = validate_condition({"fact": "f.failed_logins_45m", "op": "gte", "value": 1}, text)
    assert any("2" in e for e in errors) and any("1" in e for e in errors)
    # a number that only a fact's window explains is fine; a number hiding inside another fact's name is not
    assert not validate_condition({"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, text)
    text = "If outgoing payments in the 10 minutes before this one are 1 or more, " + APPROVE
    assert validate_condition({"fact": "f.out_count_10m", "op": "gte", "value": 2}, text)
    # wrong window: 30 is not in the text, 45 is unexplained
    text = "If outgoing payments in the 45 minutes before this one are 3 or more, " + APPROVE
    assert validate_condition({"fact": "f.out_count_30m", "op": "gte", "value": 3}, text)
    assert not validate_condition({"fact": "undefined:out_count_45m", "op": "gte", "value": 3}, text)


def test_validator_fixed_feature_numbers_and_enums():
    text = "If 2 or more transfers or MFS cash-outs of 10000 Taka or more were made from this device in the 60 minutes before this one, " + APPROVE
    assert not validate_condition({"fact": "f.dev_big_60m", "op": "gte", "value": 2}, text)
    text = "If the customer is aged 60 or more, " + APPROVE
    assert not validate_condition({"fact": "event.customer.age_band", "op": "eq", "value": "60+"}, text)
    assert validate_condition({"fact": "event.customer.age_band", "op": "gte", "value": 60}, "If aged 59, " + APPROVE)
    text = "If it is for elderly customers, " + APPROVE
    assert validate_condition({"fact": "event.customer.segment", "op": "eq", "value": "Elderly"}, text)
    assert not validate_condition({"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}, text)
    text = 'If the segment is "elderly", ' + APPROVE                                      # quoted: exact, never matches
    assert not validate_condition({"fact": "event.customer.segment", "op": "eq", "value": "elderly"}, text)


def test_validator_bool_vs_number_one():
    text = "If whether the payee is new equals the number 1, " + APPROVE
    assert not validate_condition({"fact": "counterparty.is_new", "op": "eq", "value": 1}, text)
    text = "If the payee is new and the amount is 1 or more, " + APPROVE
    assert validate_condition({"all": [{"fact": "counterparty.is_new", "op": "eq", "value": 1},
                                       {"fact": "event.amount", "op": "gte", "value": 1}]}, text)


def test_validator_limits_depth_and_accepts_empty_group():
    leaf = {"fact": "event.amount", "op": "gte", "value": 1}
    five = {"all": [{"any": [{"not": {"all": [{"any": [leaf]}]}}]}]}
    assert not validate_condition(five)
    assert validate_condition({"all": [five]})
    assert not validate_condition({"all": []})
    assert not validate_condition({"any": []})


@pytest.mark.parametrize(("raw_fact", "fact"), [
    ("counterparty.bank", "event.counterparty.bank"),         # seen live (Groq)
    ("customer.segment", "event.customer.segment"),
    ("counterparty.is_new", "counterparty.is_new"),           # a built-in keeps its name
    ("f.out_count_45m", "undefined:out_count_45m"),           # seen live (Groq): undefined window
    ("f.out_count_60m", "f.out_cnt_60m"),                     # lookalike: the table's name for window 60
    ("f.out_cnt_10m", "f.out_count_10m"),
    ("f.failed_logins_25m", "f.failed_25m"),
    ("f.failed_50m", "undefined:failed_logins_50m"),
    ("f.out_sum_45m", "undefined:out_sum_45m"),
    ("f.out_sum_30m_inc", "f.out_sum_30m_inc"),
    ("f.cash_count_10m", "f.cash_count_10m"),                 # other families are left for the validator
])
def test_canonical_fact_names(raw_fact, fact):
    assert compiler._normalize({"fact": raw_fact, "op": "gte", "value": 1})["fact"] == fact


def test_is_missing_without_value_is_normalized():
    raw = json.dumps({"conditions": [{"i": 0, "when": {"fact": "event.memo", "op": "is_missing"}}]})
    valid, failed = compiler._parse_response(raw, ["If the memo is missing or null, " + APPROVE])
    assert not failed and valid[0] == {"fact": "event.memo", "op": "is_missing", "value": None}


# --- compile_ruleset ----------------------------------------------------------------------------

def test_night_zero_rules_compile_and_cache(monkeypatch):
    calls = []

    async def fake_complete(prompt, timeout, **_):
        calls.append(prompt)
        return reply(W1, W2)

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    rs = {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "R-ATO-02", "priority": 10, "enabled": True, "text": R1},
        {"id": "R-ATO-03", "priority": 20, "enabled": True, "text": R2},
        {"id": "disabled", "priority": 1, "enabled": False, "text": "If magic, " + APPROVE},
    ]}
    compiled = asyncio.run(compiler.compile_ruleset(rs))
    assert [rule.when for rule in compiled.rules] == [W1, W2]
    assert [(r.id, r.decision, r.reason, r.freeze, r.stop) for r in compiled.rules] == [
        ("R-ATO-02", "DECLINE", "ACCOUNT_TAKEOVER", True, True), ("R-ATO-03", "HOLD", "ACCOUNT_TAKEOVER", False, False)]
    assert "If magic" not in calls[0]
    asyncio.run(compiler.compile_ruleset(rs))
    assert len(calls) == 1


def test_update_only_sends_new_texts(monkeypatch):
    prompts = []

    async def fake_complete(prompt, timeout, **_):
        prompts.append(prompt)
        return reply(W1) if len(prompts) == 1 else reply(W2)

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    asyncio.run(compiler.compile_ruleset(ruleset(R1, version="R-1")))
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(R1, R2, version="R-2")))
    assert [r.when for r in compiled.rules] == [W1, W2]
    assert len(prompts) == 2 and "[0] " + R2 in prompts[1] and "[1]" not in prompts[1].split("## Rules to translate")[1]
    asyncio.run(compiler.compile_ruleset(ruleset(R2, R1, version="R-3")))          # all texts cached
    assert len(prompts) == 2


def test_wrong_count_triggers_second_attempt_for_failed_rule_only(monkeypatch):
    prompts = []

    async def fake_complete(prompt, timeout, **_):
        prompts.append(prompt)
        return reply(W1) if len(prompts) == 1 else reply(W2)

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(R1, R2)))
    assert [r.when for r in compiled.rules] == [W1, W2]
    assert len(prompts) == 2 and "rejected" in prompts[1] and R1 not in prompts[1].split("## Rules to translate")[1]


def test_validation_failing_twice_is_compile_error(monkeypatch):
    calls = 0

    async def fake_complete(prompt, timeout, **_):
        nonlocal calls
        calls += 1
        return reply({"fact": "f.failed_logins_45m", "op": "gte", "value": 3})       # 3 is not in the text

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert calls == 2
    assert not compiler._RULE_CACHE and not compiler._RULESET_CACHE


def test_bad_outcome_fails_without_llm_call(monkeypatch):
    async def fake_complete(prompt, timeout, **_):
        raise AssertionError("no call expected")

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset("If the amount is 5, decline it as card testing")))


def test_concurrent_identical_rulesets_share_one_call(monkeypatch):
    calls = 0

    async def fake_complete(prompt, timeout, **_):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return reply(W2)

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def both():
        return await asyncio.gather(compiler.compile_ruleset(ruleset(R2)), compiler.compile_ruleset(ruleset(R2)))

    a, b = asyncio.run(both())
    assert a is b and calls == 1


def test_concurrent_different_rulesets_are_batched_into_one_call(monkeypatch):
    prompts = []

    async def fake_complete(prompt, timeout, gemini_timeout=None):
        prompts.append(prompt)
        await asyncio.sleep(0.05)
        texts = prompt.split("## Rules to translate")[1]
        return reply(*[W1 if f"] {R1}" in line else W2 for line in texts.split("\n\n") if line.startswith("[")])

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def three():
        return await asyncio.gather(compiler.compile_ruleset(ruleset(R1, version="A")),
                                    compiler.compile_ruleset(ruleset(R2, version="B")),
                                    compiler.compile_ruleset(ruleset(R1, R2, version="C")))

    a, b, c = asyncio.run(three())
    assert len(prompts) == 1 and [r.when for r in c.rules] == [W1, W2] and a.rules[0].when == W1 and b.rules[0].when == W2


# --- llm provider chain (HTTP mocked) ----------------------------------------------------------

@pytest.fixture
def providers(monkeypatch):
    for k, v in {"GEMINI_API_KEY": "g", "GEMINI_MODEL": "gemini-x", "GROQ_API_KEY": "q", "GROQ_MODEL": "openai/gpt-oss-120b"}.items():
        monkeypatch.setenv(k, v)
    calls = []
    behaviour = {"gemini": "ok", "groq": "ok"}

    def fake(name):
        async def call(model, prompt, timeout):
            calls.append((name, round(timeout, 2)))
            kind = behaviour[name]
            if type(kind) is list:                     # a script: one behaviour per call
                kind = kind.pop(0)
            if kind == "ok":
                return reply(W2)
            if kind == "hang":
                await asyncio.sleep(timeout)
                raise llm._ProviderError(name, "timeout")
            raise llm._ProviderError(name, kind, 30.0 if kind == "429" else None)
        return call

    monkeypatch.setitem(llm._CALL, "gemini", fake("gemini"))
    monkeypatch.setitem(llm._CALL, "groq", fake("groq"))
    return calls, behaviour


@pytest.mark.parametrize("failure", ["429", "hang", "http 503"])
def test_gemini_failure_falls_back_to_groq_in_same_compile(providers, failure, monkeypatch):
    monkeypatch.setattr(llm, "GEMINI_TIMEOUT_S", 0.2)
    calls, behaviour = providers
    behaviour["gemini"] = failure
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert compiled.rules[0].when == W2
    assert [c[0] for c in calls] == ["gemini", "groq"]
    assert (llm._cooldown.get(("gemini", "gemini-x"), 0) > time.monotonic()) == (failure == "429")


def test_gemini_skipped_for_60s_after_429(providers):
    calls, behaviour = providers
    behaviour["gemini"] = "429"
    asyncio.run(llm.complete("p", 6))
    asyncio.run(llm.complete("p", 6))
    assert [c[0] for c in calls] == ["gemini", "groq", "groq"]
    assert 59 < llm._cooldown[("gemini", "gemini-x")] - time.monotonic() <= 60
    assert calls[0][1] == 2.5


def test_overloaded_gemini_is_retried_when_groq_is_rate_limited(providers):
    calls, behaviour = providers
    behaviour["gemini"] = ["http 503", "ok"]
    behaviour["groq"] = "429"
    assert json.loads(asyncio.run(llm.complete("p", 6)))
    assert [c[0] for c in calls] == ["gemini", "groq", "gemini"]
    assert 29 < llm._cooldown[("groq", "openai/gpt-oss-120b")] - time.monotonic() <= 30   # Groq's retry-after


def test_model_lists_are_tried_in_order(providers, monkeypatch):
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b, openai/gpt-oss-20b")
    calls, behaviour = providers
    behaviour["gemini"] = "429"
    behaviour["groq"] = ["429", "ok"]
    asyncio.run(llm.complete("p", 6))
    assert [c[0] for c in calls] == ["gemini", "groq", "groq"]
    assert llm.last_provider == "groq:openai/gpt-oss-20b"


def test_extra_gemini_models_come_after_groq(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-a, gemini-b")
    monkeypatch.setenv("GROQ_MODEL", "groq-a")
    assert llm._chain() == [("gemini", "gemini-a"), ("groq", "groq-a"), ("gemini", "gemini-b")]
    monkeypatch.delenv("GROQ_API_KEY")
    assert llm._chain() == [("gemini", "gemini-a"), ("gemini", "gemini-b")]


def test_big_ruleset_gets_a_longer_gemini_try(providers):
    calls, _ = providers
    texts = [f"If the amount is {n} Taka or more, " + APPROVE for n in range(1, 7)]
    asyncio.run(compiler._compile_texts(texts, time.monotonic() + 6))
    assert calls[0] == ("gemini", 3.5)


def test_both_providers_failing_is_compile_error_within_budget(providers, monkeypatch):
    monkeypatch.setattr(compiler, "COMPILE_BUDGET_S", 0.6)
    calls, behaviour = providers
    behaviour["gemini"] = behaviour["groq"] = "hang"
    start = time.monotonic()
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert time.monotonic() - start < 0.9


def test_both_providers_hang_with_real_budget(providers):
    calls, behaviour = providers
    behaviour["gemini"] = behaviour["groq"] = "hang"
    start = time.monotonic()
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert time.monotonic() - start <= compiler.COMPILE_BUDGET_S + 0.2
    assert calls[0] == ("gemini", 2.5)


def test_no_provider_configured_is_llm_error(monkeypatch):
    for k in ("GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.complete("p", 1))
