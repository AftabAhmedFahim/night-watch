"""English ruleset -> CompiledRuleset. Owner: Person A."""
from __future__ import annotations

import json
import re
import time
from typing import Any

from app.rules import llm
from app.rules.prompt import VALID_EVENT_PATHS, VALID_KEYWORDS, build_prompt
from app.types import CompiledRule, CompiledRuleset


class CompileError(Exception):
    """Raised when a ruleset cannot be compiled safely."""


_RULESET_CACHE: dict[str, CompiledRuleset] = {}
_RULE_CACHE: dict[str, dict] = {}
_OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"})
_NUMERIC_OPS = frozenset({"gt", "gte", "lt", "lte"})
_ARRAY_OPS = frozenset({"in", "not_in", "contains_any"})
_OUTCOMES = (("approve it", "APPROVE"), ("hold it", "HOLD"), ("decline it", "DECLINE"))
_REASONS = (("as an account takeover", "ACCOUNT_TAKEOVER"), ("as mule activity", "MULE_ACTIVITY"),
            ("as a social engineering scam", "SOCIAL_ENGINEERING_SCAM"), ("as card testing", "CARD_TESTING"),
            ("as a dormant reactivation", "DORMANT_REACTIVATION"), ("with no fraud reason", "NONE"))


def parse_outcome(text: str) -> tuple[str, str, bool, bool]:
    """Return fixed outcome words, independently of the LLM."""
    lowered = text.casefold()
    decisions = [value for phrase, value in _OUTCOMES if re.search(rf"\b{re.escape(phrase)}\b", lowered)]
    reasons = [value for phrase, value in _REASONS if phrase in lowered]
    stops = [value for phrase, value in (("don't check any further rules", True), ("keep checking the rest", False)) if phrase in lowered]
    if len(decisions) != 1 or len(reasons) != 1 or len(stops) != 1:
        raise CompileError("outcome needs exactly one decision, reason, and stop phrase")
    return decisions[0], reasons[0], "freeze the account" in lowered, stops[0]


def _fact_is_valid(fact: Any) -> bool:
    return type(fact) is str and (fact in VALID_KEYWORDS or fact.startswith("undefined:") or
        (fact.startswith("event.") and fact[6:] in VALID_EVENT_PATHS))


def _flatten(value: Any) -> list[Any]:
    if type(value) is list:
        return [item for child in value for item in _flatten(child)]
    return [value]


def validate_condition(condition: Any, text: str = "") -> list[str]:
    """Return structural, typing, vocabulary, and literal-coverage errors."""
    errors: list[str] = []
    values: list[Any] = []
    facts: list[str] = []

    def walk(node: Any, depth: int) -> None:
        if depth > 5:
            errors.append("condition nesting exceeds 5 levels")
            return
        if type(node) is not dict:
            errors.append("each condition must be an object")
            return
        keys = set(node)
        if keys == {"fact", "op", "value"}:
            fact, op, value = node["fact"], node["op"], node["value"]
            if not _fact_is_valid(fact): errors.append(f"invalid fact: {fact!r}")
            if op not in _OPS:
                errors.append(f"invalid op: {op!r}")
            elif op in _NUMERIC_OPS and type(value) is not int:
                errors.append(f"{op} needs an integer, never a boolean")
            elif op in _ARRAY_OPS and type(value) is not list:
                errors.append(f"{op} needs an array")
            elif op == "contains_any" and any(type(item) is not str for item in value):
                errors.append("contains_any needs only strings")
            facts.append(fact) if type(fact) is str else None
            values.extend(_flatten(value))
            return
        if keys == {"not"}:
            walk(node["not"], depth + 1)
        elif keys in ({"all"}, {"any"}):
            children = node.get("all", node.get("any"))
            if type(children) is not list:
                errors.append("all/any needs an array")
            else:
                for child in children: walk(child, depth + 1)
        else:
            errors.append("condition must be exactly a leaf, all, any, or not object")

    walk(condition, 1)
    if errors or not text:
        return errors
    for quoted in re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', text):
        try: expected = json.loads(f'"{quoted}"')
        except json.JSONDecodeError: expected = quoted
        if expected not in values:
            errors.append(f"quoted string missing from AST: {expected!r}")
    for token in re.findall(r"(?<![\w-])-?\d+(?!\w)", text):
        number = int(token)
        if number not in values and not any(token in fact for fact in facts) and not any(token in value for value in values if type(value) is str):
            errors.append(f"integer missing from AST: {number}")
    return errors


def _parse_response(raw: str, texts: list[str], outcomes: list[tuple[str, str, bool, bool]]) -> tuple[dict[int, dict], dict[int, str]]:
    try:
        rows = json.loads(raw)["conditions"]
        if type(rows) is not list: raise ValueError
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return {}, {i: "response must be a JSON object with a conditions array" for i in range(len(texts))}
    valid: dict[int, dict] = {}
    failed: dict[int, str] = {}
    for row in rows:
        if type(row) is not dict or type(row.get("i")) is not int or not 0 <= row["i"] < len(texts):
            continue
        i = row["i"]
        if i in valid or i in failed:
            valid.pop(i, None)
            failed[i] = "duplicate condition index"
            continue
        errors = validate_condition(row.get("when"), texts[i])
        if (row.get("decision"), row.get("reason"), row.get("freeze"), row.get("stop")) != outcomes[i]:
            errors.append("LLM outcome disagrees with regex outcome")
        if errors: failed[i] = "; ".join(errors)
        else: valid[i] = row["when"]
    for i in range(len(texts)):
        if i not in valid and i not in failed: failed[i] = "missing, duplicate, or out-of-range condition index"
    return valid, failed


async def compile_conditions(texts: list[str], deadline: float) -> list[dict]:
    """One provider call per attempt for all supplied texts; deadline is monotonic."""
    outcomes = [parse_outcome(text) for text in texts]
    pending, compiled, repair_errors = list(range(len(texts))), {}, None
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (attempt and remaining < 1): break
        batch_texts = [texts[i] for i in pending]
        try:
            raw = await llm.complete(build_prompt(batch_texts, repair_errors), remaining)
        except llm.LLMError as error:
            raise CompileError("providers failed") from error
        valid, failures = _parse_response(raw, batch_texts, [outcomes[i] for i in pending])
        for local, when in valid.items(): compiled[pending[local]] = when
        if not failures: return [compiled[i] for i in range(len(texts))]
        repair_errors = [f"rule [{i}]: {failures[i]}" for i in sorted(failures)]
        pending = [pending[i] for i in sorted(failures)]
    raise CompileError("condition validation failed")


async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    """Compile enabled rules, caching successful exact ruleset and exact-text results."""
    cache_key = json.dumps(ruleset_json, sort_keys=True, separators=(",", ":"))
    if (cached := _RULESET_CACHE.get(cache_key)) is not None: return cached
    enabled = [rule for rule in ruleset_json["rules"] if rule["enabled"]]
    outcomes = [parse_outcome(rule["text"]) for rule in enabled]
    misses = list(dict.fromkeys(rule["text"] for rule in enabled if rule["text"] not in _RULE_CACHE))
    if misses:
        _RULE_CACHE.update(zip(misses, await compile_conditions(misses, time.monotonic() + 6)))
    result = CompiledRuleset(ruleset_json["version"], ruleset_json["default"]["decision"], ruleset_json["default"]["reason"], [
        CompiledRule(rule["id"], rule["priority"], rule["enabled"], _RULE_CACHE[rule["text"]], outcome[0], outcome[1], outcome[2], outcome[3])
        for rule, outcome in zip(enabled, outcomes)
    ])
    _RULESET_CACHE[cache_key] = result
    return result
