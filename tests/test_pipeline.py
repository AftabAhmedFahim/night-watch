"""Tests for pipeline. Owner: Person D. Compiler and evaluator are faked."""
import asyncio

import pytest

from app import pipeline
from app.ledger import Ledger
from app.rules import compiler, evaluator
from app.types import CompiledRule, CompiledRuleset, Event, RuleResult, Session

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
RULES = {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
RULESET = CompiledRuleset("R-1", "APPROVE", "NONE",
                          [CompiledRule("R-X", 10, True, {"all": []}, "APPROVE", "NONE")])


def ev(seq, type_, ts="2026-12-10T23:00:00+06:00", **fields):
    return Event.from_body({"session_id": "S", "seq": seq, "type": type_, "ts": ts, "received_at": ts, **fields})


def start(cap=5):
    return ev(1, "SESSION_START", config={
        "night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500, "rules": RULES,
        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000},
                     {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]})


def transfer(seq, amount, ts="2026-12-10T23:00:00+06:00", to="X-1", rail="NPSB", acct="A-1"):
    return ev(seq, "TRANSFER", ts, account_id=acct, amount=amount, rail=rail, device_id="D", geo="Dhaka",
              customer={"id": "C-1"}, counterparty={"account_id": to, "bank": "B", "name": "N", "first_seen": None})


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def session(monkeypatch):
    async def ok(rules_json):
        return RULESET
    monkeypatch.setattr(compiler, "compile_ruleset", ok)
    s = Session("S", ledger=Ledger())
    assert run(pipeline.process(s, start())) == (200, ACK)
    return s


def decide_with(monkeypatch, decision, reason="ACCOUNT_TAKEOVER", freeze=False, matched=("R-X",)):
    def fake(rs, event, session):
        assert all(e.seq != event.seq for e in session.history)   # facts see history before this event
        return RuleResult(decision, [reason], list(matched), freeze, {"f.x": 1, "f.y": None})
    monkeypatch.setattr(evaluator, "evaluate", fake)


def test_session_start_compile_failure_keeps_default(monkeypatch):
    async def fail(rules_json):
        raise compiler.CompileError("x")
    monkeypatch.setattr(compiler, "compile_ruleset", fail)
    s = Session("S", ledger=Ledger())
    assert run(pipeline.process(s, start())) == (422, {"error": "COMPILATION_FAILED"})
    assert s.ruleset.rules == [] and s.ruleset.default_decision == "APPROVE"
    assert s.ledger.available("A-1") == 1000 and len(s.history) == 1


def test_rules_update_failure_keeps_previous(monkeypatch, session):
    async def fail(rules_json):
        raise compiler.CompileError("x")
    monkeypatch.setattr(compiler, "compile_ruleset", fail)
    assert run(pipeline.process(session, ev(2, "RULES_UPDATE", rules=RULES)))[0] == 422
    assert session.ruleset is RULESET


def test_non_money_events_ack(session):
    assert run(pipeline.process(session, ev(2, "LOGIN", customer={"id": "C-1"}, success=False))) == (200, ACK)
    assert run(pipeline.process(session, ev(3, "SESSION_END"))) == (200, ACK)
    assert [e.seq for e in session.history] == [1, 2, 3]


def test_money_in_credits_even_when_frozen(session):
    session.ledger.freeze("A-1")
    st, b = run(pipeline.process(session, ev(2, "SALARY_CREDIT", account_id="A-1", amount=500)))
    assert st == 200
    assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"]) == \
        ("APPROVE", ["NONE"], [], [], 1500)
    assert "facts" not in b and b["explanation"]


def test_frozen_and_insufficient_skip_rules(monkeypatch, session):
    def boom(*a):
        raise AssertionError("rules must not run")
    monkeypatch.setattr(evaluator, "evaluate", boom)
    _, b = run(pipeline.process(session, transfer(2, 1001)))
    assert (b["decision"], b["reason_codes"], b["matched_rules"], b["actions"], b["balance_after"]) == \
        ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 1000)
    session.ledger.freeze("A-1")
    _, b = run(pipeline.process(session, transfer(3, 10)))
    assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("DECLINE", ["ACCOUNT_FROZEN"], 1000)


def test_exact_balance_is_enough(monkeypatch, session):
    decide_with(monkeypatch, "APPROVE", "NONE")
    _, b = run(pipeline.process(session, transfer(2, 1000)))
    assert (b["decision"], b["balance_after"], b["facts"]) == ("APPROVE", 0, {"f.x": 1, "f.y": None})


def test_hold_reserves_then_capacity_exceeded(monkeypatch, session):
    session.config["hold_capacity_per_hour"] = 1
    decide_with(monkeypatch, "HOLD")
    _, b = run(pipeline.process(session, transfer(2, 100, "2026-12-10T23:10:00+06:00")))
    assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("HOLD", ["ACCOUNT_TAKEOVER"], 900)
    _, b = run(pipeline.process(session, transfer(3, 100, "2026-12-10T23:50:00+06:00")))
    assert (b["decision"], b["reason_codes"], b["matched_rules"], b["balance_after"]) == \
        ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-X"], 800)
    _, b = run(pipeline.process(session, transfer(4, 100, "2026-12-11T00:00:00+06:00")))   # new hour
    assert b["decision"] == "HOLD"


def test_capacity_exceeded_does_not_use_capacity(monkeypatch, session):
    session.config["hold_capacity_per_hour"] = 0
    decide_with(monkeypatch, "HOLD")
    run(pipeline.process(session, transfer(2, 100)))
    assert session.ledger.capacity_used == {}


def test_decline_with_freeze_then_frozen(monkeypatch, session):
    decide_with(monkeypatch, "DECLINE", freeze=True)
    _, b = run(pipeline.process(session, transfer(2, 100)))
    assert (b["decision"], b["actions"], b["balance_after"]) == \
        ("DECLINE", [{"type": "FREEZE", "account_id": "A-1"}], 1000)
    _, b = run(pipeline.process(session, transfer(3, 100)))
    assert b["reason_codes"] == ["ACCOUNT_FROZEN"]


def test_decline_without_freeze_no_action(monkeypatch, session):
    decide_with(monkeypatch, "DECLINE", freeze=False)
    _, b = run(pipeline.process(session, transfer(2, 100)))
    assert b["actions"] == [] and "A-1" not in session.ledger.frozen


def test_internal_approve_credits_receiver(monkeypatch, session):
    decide_with(monkeypatch, "APPROVE", "NONE")
    run(pipeline.process(session, transfer(2, 300, to="A-2", rail="INTERNAL")))
    assert session.ledger.available("A-2") == 300


def test_internal_hold_then_legit_credits(monkeypatch, session):
    decide_with(monkeypatch, "HOLD")
    run(pipeline.process(session, transfer(2, 300, to="A-2", rail="INTERNAL")))
    assert session.ledger.available("A-2") == 0
    run(pipeline.process(session, ev(3, "ANALYST_VERDICT", ref_seq=2, verdict="LEGIT")))
    assert (session.ledger.available("A-1"), session.ledger.available("A-2")) == (700, 300)


def test_fraud_verdict_releases_and_marks_payee(monkeypatch, session):
    decide_with(monkeypatch, "HOLD")
    run(pipeline.process(session, transfer(2, 300, to="X-7")))
    assert run(pipeline.process(session, ev(3, "ANALYST_VERDICT", ref_seq=2, verdict="FRAUD"))) == (200, ACK)
    assert session.ledger.available("A-1") == 1000 and "X-7" in session.ledger.fraud_payees


def test_fraud_verdict_on_approved_transfer_marks_payee(monkeypatch, session):
    decide_with(monkeypatch, "APPROVE", "NONE")
    run(pipeline.process(session, transfer(2, 300, to="X-8")))
    run(pipeline.process(session, ev(3, "ANALYST_VERDICT", ref_seq=2, verdict="FRAUD")))
    assert session.ledger.available("A-1") == 700 and "X-8" in session.ledger.fraud_payees


def test_verdict_on_unknown_or_future_seq_no_effect(session):
    run(pipeline.process(session, ev(2, "ANALYST_VERDICT", ref_seq=9, verdict="FRAUD")))
    run(pipeline.process(session, ev(3, "ANALYST_VERDICT", ref_seq=1, verdict="FRAUD")))
    assert session.ledger.available("A-1") == 1000 and session.ledger.fraud_payees == set()


def test_evaluator_crash_falls_back_to_default(monkeypatch, session):
    def boom(*a):
        raise RuntimeError
    monkeypatch.setattr(evaluator, "evaluate", boom)
    st, b = run(pipeline.process(session, transfer(2, 100)))
    assert (st, b["decision"], b["reason_codes"], b["matched_rules"]) == (200, "APPROVE", ["NONE"], [])
