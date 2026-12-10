"""The decision pipeline. Owner: Person D.

Spec: PS §10.2 (steps 1-7), §10.1, §10.3-10.5, RL §1.8 (compile failure).
Called by the sequencer exactly once per new valid event, in seq order.
"""
from __future__ import annotations

import asyncio
import json
import logging

from app.ledger import Hold
from app.rules import compiler, evaluator
from app.types import (MONEY_IN, MONEY_OUT, CompiledRuleset, Event, RuleResult, Session, ack,
                       error_body)

log = logging.getLogger("night-watch.pipeline")

COMPILE_GUARD_S = 7.0   # safety net only; the compiler keeps its own 6 s budget


async def process(session: Session, event: Event) -> tuple[int, dict]:
    """Route one event and return (status, body). The sequencer stores and replays it.
    Every valid processed event is appended to session.history after its own response is computed."""
    try:
        if event.type == "SESSION_START":
            return await _session_start(session, event)
        if event.type == "RULES_UPDATE":
            return await _rules_update(session, event)
        if event.type in MONEY_IN:
            return 200, _money_in(session, event)
        if event.type in MONEY_OUT:
            return 200, _money_out(session, event)
        if event.type == "ANALYST_VERDICT":
            _verdict(session, event)
        return 200, ack()
    finally:
        session.history.append(event)


# --- rulesets (RL §1.8) -------------------------------------------------------------------

def _default_only(rules_json: dict) -> CompiledRuleset:
    d = rules_json.get("default") or {}
    return CompiledRuleset(str(rules_json.get("version", "")), d.get("decision", "APPROVE"),
                           d.get("reason", "NONE"), [])


async def _compile(rules_json: dict) -> CompiledRuleset | None:
    try:
        return await asyncio.wait_for(compiler.compile_ruleset(rules_json), COMPILE_GUARD_S)
    except compiler.CompileError:
        log.warning("compile failed")
    except Exception as e:  # never 500 on a ruleset: 422 keeps the night going
        log.error("compile crashed: %s", type(e).__name__)
    return None


async def _session_start(session: Session, event: Event) -> tuple[int, dict]:
    config = event.payload["config"]
    session.config = config
    session.ledger.open(config)
    compiled = await _compile(config["rules"])
    if compiled is None:
        session.ruleset = _default_only(config["rules"])
        return 422, error_body("COMPILATION_FAILED")
    session.ruleset = compiled
    return 200, ack()


async def _rules_update(session: Session, event: Event) -> tuple[int, dict]:
    compiled = await _compile(event.payload["rules"])
    if compiled is None:
        return 422, error_body("COMPILATION_FAILED")   # previous ruleset stays in force
    session.ruleset = compiled
    return 200, ack()


# --- verdicts (PS §10.4) ------------------------------------------------------------------

def _verdict(session: Session, event: Event) -> None:
    ref_seq = event.payload["ref_seq"]
    ref = next((e for e in session.history if e.seq == ref_seq), None)   # processed events only
    session.ledger.apply_verdict(ref_seq, event.payload["verdict"], ref.payload if ref else None)


# --- money (PS §10.1, §10.2) --------------------------------------------------------------

def _money_body(decision: str, reasons: list[str], matched: list[str], actions: list[dict],
                balance_after: int, explanation: str, facts: dict | None = None) -> dict:
    body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions, "balance_after": balance_after}
    if facts is not None:
        body["facts"] = facts
    body["explanation"] = explanation
    return body


def _money_in(session: Session, event: Event) -> dict:
    """Step 1: always credited, even into a frozen account."""
    acct, amount = event.payload["account_id"], event.payload["amount"]
    session.ledger.credit(acct, amount)
    return _money_body("APPROVE", ["NONE"], [], [], session.ledger.available(acct),
                       f"APPROVE: money in, {amount} credited to {acct} (NONE); no rules apply to money in.")


def _run_rules(session: Session, event: Event) -> RuleResult:
    rs = session.ruleset or CompiledRuleset("", "APPROVE", "NONE", [])
    try:
        return evaluator.evaluate(rs, event, session)
    except Exception:
        log.exception("evaluator crashed; using the ruleset default")
        return RuleResult(rs.default_decision, [rs.default_reason], [], False, {})


def _money_out(session: Session, event: Event) -> dict:
    ledger, p = session.ledger, event.payload
    acct, amount = p["account_id"], p["amount"]

    # Step 2: frozen account.
    if acct in ledger.frozen:
        return _money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], ledger.available(acct),
                           f"DECLINE: account {acct} is frozen (ACCOUNT_FROZEN); rules not evaluated.")
    # Step 3: funds.
    if ledger.available(acct) < amount:
        return _money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], ledger.available(acct),
                           f"DECLINE: available balance {ledger.available(acct)} is lower than {amount} "
                           f"(INSUFFICIENT_FUNDS); rules not evaluated.")

    # Step 4: rule engine (history does not contain this event yet).
    r = _run_rules(session, event)
    decision, reasons, note = r.decision, list(r.reason_codes), ""

    # Step 5: hold capacity, per Dhaka hour of the event's ts.
    if decision == "HOLD" and not ledger.capacity_left(event.ts, session.config.get("hold_capacity_per_hour", 0)):
        decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        note = " Hold capacity for this hour is used up, so it is approved."

    # Step 6: freeze.
    actions: list[dict] = []
    if decision == "DECLINE" and r.freeze:
        actions = [{"type": "FREEZE", "account_id": acct}]
        ledger.freeze(acct)

    # Step 7: apply the money effect.
    internal_to = p["counterparty"]["account_id"] if event.type == "TRANSFER" and p.get("rail") == "INTERNAL" else None
    if decision == "APPROVE":
        ledger.debit(acct, amount)
        if internal_to is not None:
            ledger.credit(internal_to, amount)
    elif decision == "HOLD":
        ledger.use_capacity(event.ts)
        ledger.reserve(Hold(event.seq, acct, amount, internal_to))

    return _money_body(decision, reasons, list(r.matched_rules), actions, ledger.available(acct),
                       _explain(decision, r, note, actions), r.facts)


def _explain(decision: str, r: RuleResult, note: str, actions: list[dict]) -> str:
    """Template only, never the LLM (PS §8.2)."""
    by = ", ".join(r.matched_rules) if r.matched_rules else "default"
    facts = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in r.facts.items()) or "none"
    frozen = " Account frozen." if actions else ""
    return f"{decision} by {by} ({', '.join(r.reason_codes)}); facts: {facts}.{note}{frozen}"
