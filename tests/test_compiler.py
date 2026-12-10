"""Compiler unit tests. Provider calls are always mocked; live tests run only with NIGHTWATCH_LIVE_LLM=1."""
import asyncio
import json
import os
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
RULES_MARK = "\n\nRULES\n\n"


@pytest.fixture(autouse=True)
def clean_state():
    compiler._reset_state()
    llm._reset_state()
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


INC = "If the number of different sending accounts, including this one, ... " + APPROVE      # a "current counts" cue
EXCL = "If the number of ... in the N minutes before this one ... " + APPROVE


@pytest.mark.parametrize(("raw_fact", "text", "fact"), [
    # bare event paths
    ("counterparty.bank", "", "event.counterparty.bank"),                 # seen live (Groq)
    ("customer.segment", "", "event.customer.segment"),
    ("counterparty.is_new", "", "counterparty.is_new"),                   # a built-in keeps its name
    # outgoing count: 10/15/20/25/30 -> f.out_count_{N}m, 60 -> f.out_cnt_60m
    ("f.out_count_60m", "", "f.out_cnt_60m"),
    ("f.out_cnt_10m", "", "f.out_count_10m"),
    ("f.out_cnt_30m", "", "f.out_count_30m"),
    ("f.out_count_45m", "", "undefined:out_count_45m"),                   # seen live (Groq): no such window
    # failed logins: 20/30/45/60 -> f.failed_logins_{N}m, 25 -> f.failed_25m
    ("f.failed_logins_25m", "", "f.failed_25m"),
    ("f.failed_45m", "", "f.failed_logins_45m"),
    ("f.failed_login_60m", "", "f.failed_logins_60m"),
    ("f.failed_50m", "", "undefined:failed_logins_50m"),
    # card count: 5 cnt, 10 count, 15 txn, 30 bare
    ("f.card_count_5m", "", "f.card_cnt_5m"),
    ("f.card_cnt_10m", "", "f.card_count_10m"),
    ("f.card_count_15m", "", "f.card_txn_15m"),
    ("f.card_count_30m", "", "f.card_30m"),
    ("f.card_txn_20m", "", "undefined:card_count_20m"),
    ("f.card_max_30m", "", "f.card_max_30m"),                             # a different family: untouched
    # outgoing sum: 15/30/60/90 exclude current; 30 including current -> _inc
    ("f.out_sum_30m", INC, "f.out_sum_30m"),                              # a real keyword is never rewritten
    ("f.out_sum_30m_inc", EXCL, "f.out_sum_30m_inc"),
    ("f.out_sum_45m", EXCL, "undefined:out_sum_45m_excl"),
    ("f.out_sum_60m_inc", EXCL, "undefined:out_sum_60m_inc"),             # current counts, window 60: no such row
    # senders to payee: 15 senders, 30 cp_senders (current counts), 60 senders_to_cp (counts) / payers (excluded)
    ("f.senders_to_cp_15m", INC, "f.senders_15m"),
    ("f.senders_30m", INC, "f.cp_senders_30m"),
    ("f.senders_60m", INC, "f.senders_to_cp_60m"),
    ("f.senders_60m", EXCL, "f.payers_60m"),
    ("f.payers_60m_inc", EXCL, "f.senders_to_cp_60m"),
    ("f.senders_15m_x", EXCL, "f.senders_15m_x"),                         # not a family name: left to the validator
    ("f.payers_15m", EXCL, "undefined:senders_15m_excl"),                 # 15 with current excluded: no such row
    ("f.cash_count_10m", "", "f.cash_count_10m"),                         # other families are left to the validator
])
def test_canonical_fact_names(raw_fact, text, fact):
    assert compiler._normalize({"fact": raw_fact, "op": "gte", "value": 1}, text)["fact"] == fact


@pytest.mark.parametrize("path", sorted(compiler.VALID_EVENT_PATHS))
def test_every_bare_event_path_gets_the_prefix(path):
    assert path not in compiler.VALID_KEYWORDS
    assert compiler._canonical_fact(path) == f"event.{path}"


def test_prefix_fix_leaves_keywords_and_undefined_alone():
    for fact in ("account.balance", "counterparty.is_new", "f.out_cnt_60m", "event.memo", "undefined:customer.segment",
                 "merchant.foo"):
        assert compiler._canonical_fact(fact) == fact
    assert validate_condition({"fact": "undefined:customer.segment", "op": "eq", "value": "ELDERLY"})


@pytest.mark.parametrize("cue", ["including this one", "this transfer also counts", "counting this one",
                                 "the current one counts too", "this one included"])
def test_current_counts_cues(cue):
    assert compiler._canonical_fact("f.senders_60m", f"... in the 60 minutes, {cue}, ...") == "f.senders_to_cp_60m"


def test_undefined_aliases_never_name_a_real_keyword():
    for (family, n, current), real in compiler._ALIASES.items():
        assert real in compiler.VALID_KEYWORDS
    for name in ("undefined:out_sum_45m_excl", "undefined:senders_15m_excl", "undefined:card_count_20m"):
        assert not validate_condition({"fact": name, "op": "gte", "value": 1})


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
    assert len(prompts) == 2 and "[0] " + R2 in prompts[1] and "[1]" not in prompts[1].split(RULES_MARK)[1]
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
    assert len(prompts) == 2 and "rejected" in prompts[1] and R1 not in prompts[1].split(RULES_MARK)[1]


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

    async def fake_complete(prompt, timeout, **_):
        prompts.append(prompt)
        await asyncio.sleep(0.05)
        texts = prompt.split(RULES_MARK)[1]
        return reply(*[W1 if f"] {R1}" in line else W2 for line in texts.split("\n\n") if line.startswith("[")])

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def three():
        return await asyncio.gather(compiler.compile_ruleset(ruleset(R1, version="A")),
                                    compiler.compile_ruleset(ruleset(R2, version="B")),
                                    compiler.compile_ruleset(ruleset(R1, R2, version="C")))

    a, b, c = asyncio.run(three())
    assert len(prompts) == 1 and [r.when for r in c.rules] == [W1, W2] and a.rules[0].when == W1 and b.rules[0].when == W2


# --- isolation between concurrent compiles (sessions) ---------------------------------------------

BAD = "If the amount is 77 Taka or more, " + "hold it for the analysts as card testing and keep checking the rest."
W_BAD_WRONG = {"fact": "event.amount", "op": "gte", "value": 78}           # 78 is not in the text: always invalid


def _texts_in(prompt):
    body = prompt.split(RULES_MARK)[1]
    return [line.split("] ", 1)[1] for line in body.split("\n\n") if line.startswith("[")]


def _answer(text):
    return {R1: W1, R2: W2, BAD: W_BAD_WRONG}[text]


def test_one_sessions_invalid_rule_does_not_fail_another(monkeypatch):
    prompts = []

    async def fake_complete(prompt, timeout, **_):
        prompts.append(prompt)
        await asyncio.sleep(0.01)
        return reply(*[_answer(t) for t in _texts_in(prompt)])

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def both():
        return await asyncio.gather(compiler.compile_ruleset(ruleset(R1, BAD, version="A")),
                                    compiler.compile_ruleset(ruleset(R2, version="B")), return_exceptions=True)

    a, b = asyncio.run(both())
    assert isinstance(a, CompileError) and not isinstance(b, BaseException)
    assert b.rules[0].when == W2 and compiler._RULE_CACHE[R1] == W1
    assert len(prompts) == 2 and _texts_in(prompts[1]) == [BAD]      # one batched call, then a retry of BAD only


def test_reply_broken_by_one_session_does_not_fail_another(monkeypatch):
    async def fake_complete(prompt, timeout, **_):
        await asyncio.sleep(0.01)
        if BAD in _texts_in(prompt):
            return "not json at all"                                 # A's rule breaks the whole reply
        return reply(*[_answer(t) for t in _texts_in(prompt)])

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def both():
        return await asyncio.gather(compiler.compile_ruleset(ruleset(BAD, version="A")),
                                    compiler.compile_ruleset(ruleset(R2, version="B")), return_exceptions=True)

    a, b = asyncio.run(both())
    assert isinstance(a, CompileError) and b.rules[0].when == W2     # B retried on its own, without A's rule


def test_shared_inflight_text_failed_by_other_session_is_retried(monkeypatch):
    async def fake_complete(prompt, timeout, **_):
        await asyncio.sleep(0.05)
        if BAD in _texts_in(prompt):
            return "not json at all"
        return reply(*[_answer(t) for t in _texts_in(prompt)])

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def staggered():
        a = asyncio.ensure_future(compiler.compile_ruleset(ruleset(R2, BAD, version="A")))
        await asyncio.sleep(0.04)                                    # A's batch is in flight; B joins its R2
        b = asyncio.ensure_future(compiler.compile_ruleset(ruleset(R2, version="B")))
        return await asyncio.gather(a, b, return_exceptions=True)

    a, b = asyncio.run(staggered())
    assert isinstance(a, CompileError) and b.rules[0].when == W2


def test_identical_ruleset_failure_is_the_same_for_both(monkeypatch):
    async def fake_complete(prompt, timeout, **_):
        return reply(W_BAD_WRONG)

    monkeypatch.setattr(compiler.llm, "complete", fake_complete)

    async def both():
        return await asyncio.gather(compiler.compile_ruleset(ruleset(BAD)), compiler.compile_ruleset(ruleset(BAD)),
                                    return_exceptions=True)

    assert all(isinstance(r, CompileError) for r in asyncio.run(both()))


# --- llm provider chain (HTTP mocked) ----------------------------------------------------------

GEMINI, GROQ, MISTRAL = ("gemini", "gemini-x"), ("groq", "openai/gpt-oss-120b"), ("mistral", "mistral-small-latest")


@pytest.fixture
def providers(monkeypatch):
    for k, v in {"GEMINI_API_KEY": "g", "GEMINI_MODEL": "gemini-x", "GROQ_API_KEY": "q",
                 "GROQ_MODEL": "openai/gpt-oss-120b", "MISTRAL_MODEL": "mistral-small-latest"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    calls = []
    behaviour = {"gemini": "ok", "groq": "ok", "mistral": "ok"}
    headers = {}

    async def fake_call(name, model, prompt, timeout):
        calls.append((name, round(timeout, 2)))
        kind = behaviour[name]
        if type(kind) is list:                     # a script: one behaviour per call
            kind = kind.pop(0)
        if kind == "ok":
            return reply(W2), None, headers.get(name, {})
        if kind == "hang":
            await asyncio.sleep(timeout)
            raise llm._ProviderError(name, "timeout")
        raise llm._ProviderError(name, kind, 30.0 if kind == "429" else None)

    monkeypatch.setattr(llm, "_call", fake_call)
    return calls, behaviour, headers


def names(calls):
    return [c[0] for c in calls]


def test_fastest_provider_first(providers):
    calls, _, _ = providers
    asyncio.run(llm.complete("p", 6))
    assert names(calls) == ["groq"] and llm.last_provider == "groq:openai/gpt-oss-120b"
    assert calls[0][1] == 2.5                      # first try is capped while a fallback exists


def test_observed_latency_reorders(providers):
    calls, _, _ = providers
    llm._state(GROQ).latency, llm._state(GEMINI).latency = 3.0, 1.0
    asyncio.run(llm.complete("p", 6))
    assert names(calls) == ["gemini"]


@pytest.mark.parametrize("failure", ["429", "hang", "http 503"])
def test_failure_falls_back_in_same_compile(providers, failure, monkeypatch):
    monkeypatch.setattr(llm, "FIRST_TRY_S", 0.2)
    calls, behaviour, _ = providers
    behaviour["groq"] = failure
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert compiled.rules[0].when == W2
    assert names(calls) == ["groq", "gemini"]
    assert (llm._state(GROQ).cooldown_until > time.monotonic()) == (failure == "429")


def test_gemini_cools_down_60s_after_429(providers):
    calls, behaviour, _ = providers
    llm._state(GROQ).cooldown_until = time.monotonic() + 100
    behaviour["gemini"] = "429"
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.complete("p", 6))
    assert 29 < llm._state(GEMINI).cooldown_until - time.monotonic() <= 30     # retry-after wins when given
    llm._reset_state()
    calls.clear()

    async def no_retry_after(name, model, prompt, timeout):
        calls.append((name, timeout))
        raise llm._ProviderError(name, "429")

    llm._call, saved = no_retry_after, llm._call
    try:
        llm._state(GROQ).cooldown_until = time.monotonic() + 100
        with pytest.raises(llm.LLMError):
            asyncio.run(llm.complete("p", 6))
    finally:
        llm._call = saved
    assert 59 < llm._state(GEMINI).cooldown_until - time.monotonic() <= 60


def test_local_token_limit_skips_groq_without_calling_it(providers):
    calls, _, _ = providers
    prompt = "x" * 9000                            # ~3400 estimated tokens: 2 fit in Groq's 8000/min, not 3
    for _ in range(3):
        asyncio.run(llm.complete(prompt, 6))
    assert names(calls) == ["groq", "groq", "gemini"]


def test_local_request_limit(providers, monkeypatch):
    calls, _, _ = providers
    monkeypatch.setitem(llm.PROVIDERS, "groq", llm.Provider(llm.PROVIDERS["groq"].url, llm.Limits(rpm=2, tpm=10**9), 1.2))
    for _ in range(3):
        asyncio.run(llm.complete("p", 6))
    assert names(calls) == ["groq", "groq", "gemini"]


def test_groq_remaining_tokens_header_is_respected(providers):
    calls, _, headers = providers
    headers["groq"] = {"x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "45.5s"}
    asyncio.run(llm.complete("p" * 3000, 6))
    asyncio.run(llm.complete("p" * 3000, 6))
    assert names(calls) == ["groq", "gemini"]
    assert 44 < llm._state(GROQ).remote_reset_at - time.monotonic() <= 45.5


def test_everything_over_local_limit_still_tries(providers, monkeypatch):
    calls, _, _ = providers
    tiny = llm.Limits(rpm=0, tpm=0)
    for name in ("gemini", "groq"):
        monkeypatch.setitem(llm.PROVIDERS, name, llm.Provider(llm.PROVIDERS[name].url, tiny, llm.PROVIDERS[name].latency_s))
    assert json.loads(asyncio.run(llm.complete("p", 6)))
    assert names(calls) == ["groq"]


def test_overloaded_provider_is_retried_in_second_pass(providers):
    calls, behaviour, _ = providers
    behaviour["groq"] = ["http 503", "ok"]
    behaviour["gemini"] = "429"
    assert json.loads(asyncio.run(llm.complete("p", 6)))
    assert names(calls) == ["groq", "gemini", "groq"]


def test_gemini_model_list_in_order(providers, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash, gemini-3-flash-preview")
    monkeypatch.delenv("GROQ_API_KEY")
    assert llm._chain() == [("gemini", "gemini-3.5-flash"), ("gemini", "gemini-3-flash-preview")]
    calls, behaviour, _ = providers
    behaviour["gemini"] = ["429", "ok"]
    asyncio.run(llm.complete("p", 6))
    assert llm.last_provider == "gemini:gemini-3-flash-preview"


def test_mistral_needs_key_and_verification(providers, monkeypatch):
    assert MISTRAL not in llm._chain()                         # no key
    monkeypatch.setenv("MISTRAL_API_KEY", "m")
    monkeypatch.setitem(llm.VERIFIED, "mistral", False)
    assert MISTRAL not in llm._chain()                         # key, but not verified
    monkeypatch.setitem(llm.VERIFIED, "mistral", True)
    assert llm._chain() == [GEMINI, GROQ, MISTRAL]


def test_mistral_one_request_per_second(providers, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "m")
    monkeypatch.setitem(llm.VERIFIED, "mistral", True)
    monkeypatch.delenv("GROQ_API_KEY")
    calls, _, _ = providers
    asyncio.run(llm.complete("p", 6))
    asyncio.run(llm.complete("p", 6))                          # < 1 s later: Mistral skipped, not waited for
    assert names(calls) == ["mistral", "gemini"]


def test_big_ruleset_gets_a_longer_first_try(providers):
    calls, _, _ = providers
    texts = [f"If the amount is {n} Taka or more, " + APPROVE for n in range(1, 7)]
    asyncio.run(compiler._compile_texts(texts, time.monotonic() + 6))
    assert calls[0] == ("groq", 3.5)


def test_both_providers_failing_is_compile_error_within_budget(providers, monkeypatch):
    monkeypatch.setattr(compiler, "COMPILE_BUDGET_S", 0.6)
    calls, behaviour, _ = providers
    behaviour["gemini"] = behaviour["groq"] = "hang"
    start = time.monotonic()
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert time.monotonic() - start < 0.9


def test_both_providers_hang_with_real_budget(providers):
    calls, behaviour, _ = providers
    behaviour["gemini"] = behaviour["groq"] = "hang"
    start = time.monotonic()
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert time.monotonic() - start <= compiler.COMPILE_BUDGET_S + 0.2
    assert calls[0] == ("groq", 2.5)


def test_no_provider_configured_is_llm_error(monkeypatch):
    for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.complete("p", 1))


def test_real_http_is_blocked_under_pytest(monkeypatch):
    monkeypatch.delenv("NIGHTWATCH_LIVE_LLM", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setenv("GROQ_MODEL", "m")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    start = time.monotonic()
    with pytest.raises(llm.LLMError, match="blocked under pytest"):
        asyncio.run(llm.complete("p", 6))
    assert time.monotonic() - start < 0.5


# --- live (off by default: NIGHTWATCH_LIVE_LLM=1 pytest -k live) ------------------------------------

live = pytest.mark.skipif(os.getenv("NIGHTWATCH_LIVE_LLM") != "1", reason="live LLM test; set NIGHTWATCH_LIVE_LLM=1")


@live
def test_live_night_zero_r2():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))
    r2_ato02 = ("Decline it as an account takeover and freeze the account when three things come together: the customer's "
                "latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, "
                "and either the amount is at least 50000 Taka or this account already made at least 1 outgoing payment (a "
                "transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one. Once that matches, "
                "don't check any further rules.")
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(r2_ato02, R2, version="R-2")))
    assert [r.when for r in compiled.rules] == [W1, W2]


# --- final pass over models skipped for local headroom -------------------------------------------

GEMINI_A, GEMINI_B = ("gemini", "gemini-a"), ("gemini", "gemini-b")


def _groq_over_local_estimate():
    llm._state(GROQ).start(time.monotonic(), 8_000)      # local tracker: Groq's 8000 tokens/min already used


def test_gemini_429s_then_groq_skipped_locally_is_still_tried(providers, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-a,gemini-b")
    calls, behaviour, _ = providers
    behaviour["gemini"] = "429"
    _groq_over_local_estimate()
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert compiled.rules[0].when == W2
    assert names(calls) == ["gemini", "gemini", "groq"]
    assert llm.last_provider == "groq:openai/gpt-oss-120b"


def test_every_provider_rate_limited_is_compile_error_within_budget(providers, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-a,gemini-b")
    calls, behaviour, _ = providers
    behaviour["gemini"] = behaviour["groq"] = "429"
    _groq_over_local_estimate()
    started = time.monotonic()
    with pytest.raises(CompileError):
        asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert time.monotonic() - started < compiler.COMPILE_BUDGET_S
    assert sorted(names(calls)) == ["gemini", "gemini", "groq"]        # each model at most once


def test_first_model_succeeding_skips_final_pass(providers):
    calls, _, _ = providers
    llm._state(GEMINI).start(time.monotonic(), 250_000)  # Gemini over its local estimate; never needed
    compiled = asyncio.run(compiler.compile_ruleset(ruleset(R2)))
    assert compiled.rules[0].when == W2
    assert names(calls) == ["groq"]


def test_non_transient_failure_does_not_force_skipped_model(providers):
    calls, behaviour, _ = providers
    behaviour["gemini"] = "http 401"
    _groq_over_local_estimate()
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.complete("p", 6))
    assert "groq" not in names(calls)
