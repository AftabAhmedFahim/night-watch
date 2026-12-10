"""Rule evaluation and strict condition semantics."""
from __future__ import annotations

import unicodedata
from typing import Any

from app.facts import BUILTINS, resolve
from app.features import FEATURES
from app.types import CompiledRuleset, Event, MISSING, RuleResult, Session

DECISION_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def eval_condition(cond: dict, get_fact) -> bool:
    if "all" in cond:
        return all(eval_condition(child, get_fact) for child in cond["all"])
    if "any" in cond:
        return any(eval_condition(child, get_fact) for child in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], get_fact)
    if "fact" not in cond:
        return False
    fact = get_fact(cond["fact"])
    op = cond.get("op")
    if op == "is_missing":
        return fact is MISSING or fact is None
    if fact is MISSING or fact is None:
        return False
    value = cond.get("value")
    if op in {"eq", "neq"}:
        if type(fact) is not type(value):
            return False
        return fact == value if op == "eq" else fact != value
    if op in {"gt", "gte", "lt", "lte"}:
        if type(fact) is not int or type(value) is not int:
            return False
        return {"gt": fact > value, "gte": fact >= value,
                "lt": fact < value, "lte": fact <= value}[op]
    if op in {"in", "not_in"}:
        if type(value) is not list:
            return False
        equal = any(type(fact) is type(item) and fact == item for item in value)
        return equal if op == "in" else not equal
    if op == "contains_any":
        if type(fact) is not str or type(value) is not list or not all(type(item) is str for item in value):
            return False
        fact = unicodedata.normalize("NFC", fact).lower()
        return any(unicodedata.normalize("NFC", item).lower() in fact for item in value)
    return False


def facts_read(compiled: CompiledRuleset) -> list[str]:
    names: list[str] = []

    def visit(cond: dict) -> None:
        if "fact" in cond:
            name = cond["fact"]
            if not name.startswith("event.") and name not in names:
                names.append(name)
        for key in ("all", "any"):
            for child in cond.get(key, []):
                visit(child)
        if "not" in cond:
            visit(cond["not"])

    for rule in compiled.rules:
        if rule.enabled:
            visit(rule.when)
    return names


def evaluate(compiled: CompiledRuleset, event: Event, session: Session) -> RuleResult:
    cached: dict[str, Any] = {}

    def get_fact(name: str) -> Any:
        if name not in cached:
            cached[name] = resolve(name, event, session)
        return cached[name]

    matched: list[str] = []
    decisions: list[str] = []
    reasons: list[str] = []
    freeze = False
    for rule in sorted((rule for rule in compiled.rules if rule.enabled), key=lambda r: (r.priority, r.id)):
        if eval_condition(rule.when, get_fact):
            matched.append(rule.id)
            decisions.append(rule.decision)
            if rule.reason != "NONE" and rule.reason not in reasons:
                reasons.append(rule.reason)
            freeze = freeze or (rule.decision == "DECLINE" and rule.freeze)
            if rule.stop:
                break

    if matched:
        decision = max(decisions, key=DECISION_SEVERITY.__getitem__)
        if not reasons:
            reasons = ["NONE"]
    else:
        decision = compiled.default_decision
        reasons = [compiled.default_reason]

    facts: dict[str, Any] = {}
    for name in facts_read(compiled):
        if name not in FEATURES and name not in BUILTINS:
            continue
        value = get_fact(name)
        facts[name] = None if value is MISSING else value
    return RuleResult(decision, reasons, matched, freeze, facts)
