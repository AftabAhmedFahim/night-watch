"""English ruleset -> CompiledRuleset. Owner: Person A.

Outcome (decision, reason, freeze, stop) is regex-parsed from the text, never asked of the LLM.
Conditions come from ONE LLM call per ruleset (only texts not already cached), then a strict validator.
A second attempt is made only for the rules that failed validation, with the validator's errors in the prompt.
Spec: RL §1.1-§1.8, §2.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from app.rules import llm
from app.rules.prompt import (BOOL_FACTS, ENUMS, FIXED_NUMBERS, VALID_EVENT_PATHS, VALID_KEYWORDS,
                              build_prompt)
from app.types import CompiledRule, CompiledRuleset

COMPILE_BUDGET_S = 6.0
RETRY_MIN_S = 1.0
MAX_GROUP_DEPTH = 5


class CompileError(Exception):
    """Raised when a ruleset cannot be compiled safely (the pipeline answers 422)."""


_RULESET_CACHE: dict[str, CompiledRuleset] = {}
_RULE_CACHE: dict[str, dict] = {}
_INFLIGHT: dict[str, asyncio.Future] = {}

_OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"})
_NUMERIC_OPS = frozenset({"gt", "gte", "lt", "lte"})
_ARRAY_OPS = frozenset({"in", "not_in", "contains_any"})

# --- outcome (RL §1.7 outcome words; "the form may vary, never the word") ----------------------

_QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|“([^”]*)”')
_DECISION_RE = re.compile(r"\b(?:(approv)(?:e|es|ed|ing)|(hold)(?:s|ing)?|(held)|(declin)(?:e|es|ed|ing))\b")
_DECISION_OF = {"approv": "APPROVE", "hold": "HOLD", "held": "HOLD", "declin": "DECLINE"}
_REASONS = (("account takeover", "ACCOUNT_TAKEOVER"), ("mule activity", "MULE_ACTIVITY"),
            ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"), ("card testing", "CARD_TESTING"),
            ("dormant reactivation", "DORMANT_REACTIVATION"), ("no fraud reason", "NONE"))
_FREEZE_RE = re.compile(r"\bfreez(?:e|es|ing)\s+the\s+account\b")
_STOP_RE = re.compile(r"\b(?:don't|do not|dont)\s+check\s+any\s+further\s+rules\b")
_CONTINUE_RE = re.compile(r"\bkeep\s+checking\s+the\s+rest\b")


def _unquoted(text: str) -> str:
    """The text with quoted literals blanked out (a memo word like "hold" is not an outcome word)."""
    return _QUOTED_RE.sub(' "" ', text)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("‘", "'")).casefold()


def parse_outcome(text: str) -> tuple[str, str, bool, bool]:
    """(decision, reason, freeze, stop) from the fixed outcome words. Raises CompileError if not exactly one of each."""
    lowered = _norm(_unquoted(text))
    decisions = {_DECISION_OF[next(g for g in m.groups() if g)] for m in _DECISION_RE.finditer(lowered)}
    reasons = {code for phrase, code in _REASONS if re.search(rf"\b{phrase}\b", lowered)}
    stop, cont = bool(_STOP_RE.search(lowered)), bool(_CONTINUE_RE.search(lowered))
    if len(decisions) != 1 or len(reasons) != 1 or stop == cont:
        raise CompileError("outcome needs exactly one decision, one reason and one stop phrase")
    decision = decisions.pop()
    return decision, reasons.pop(), decision == "DECLINE" and bool(_FREEZE_RE.search(lowered)), stop


# --- validator ----------------------------------------------------------------------------------

def _is_undefined(fact: str) -> bool:
    return fact.startswith("undefined:") or fact.startswith("undefined.")


def _fact_is_valid(fact: Any) -> bool:
    return type(fact) is str and (fact in VALID_KEYWORDS or _is_undefined(fact) or
                                  (fact.startswith("event.") and fact[6:] in VALID_EVENT_PATHS))


def _real_name(name: str) -> str | None:
    """The real keyword an 'undefined:' fact spells out, if any (e.g. undefined:counterparty.bank)."""
    name = name.strip()
    for candidate in (name, f"f.{name}", f"event.{name}"):
        if candidate in VALID_KEYWORDS or (candidate.startswith("event.") and candidate[6:] in VALID_EVENT_PATHS):
            return candidate
    return None


def _flatten(value: Any) -> list[Any]:
    if type(value) is list:
        return [item for child in value for item in _flatten(child)]
    return [value]


def _quoted_strings(text: str) -> list[str]:
    out = []
    for straight, curly in _QUOTED_RE.findall(text):
        if curly:
            out.append(curly)
            continue
        try:
            out.append(json.loads(f'"{straight}"'))
        except json.JSONDecodeError:
            out.append(straight)
    return out


def _text_numbers(text: str) -> list[int]:
    return [int(t) for t in re.findall(r"(?<![\w-])-?\d+(?!\w)", _unquoted(text))]


def _fact_numbers(fact: str) -> set[int]:
    if _is_undefined(fact):
        return {int(n) for n in re.findall(r"\d+", fact)}
    nums = {int(n) for n in re.findall(r"_(\d+)m(?:_inc)?$", fact)}
    return nums | set(FIXED_NUMBERS.get(fact, ()))


def validate_condition(condition: Any, text: str = "") -> list[str]:
    """Structural, typing, vocabulary and (with `text`) literal-coverage errors. Empty list = valid."""
    errors: list[str] = []
    leaves: list[tuple[str, str, Any]] = []

    def walk(node: Any, groups: int) -> None:
        if type(node) is not dict:
            errors.append("each condition must be a JSON object")
            return
        keys = set(node)
        if keys == {"fact", "op", "value"}:
            fact, op, value = node["fact"], node["op"], node["value"]
            if not _fact_is_valid(fact):
                errors.append(f"unknown fact {fact!r}: use a keyword from the table or 'undefined:<what>'")
            elif _is_undefined(fact) and (real := _real_name(fact[10:])):
                errors.append(f"{fact!r} is defined: use {real!r}")
            if op not in _OPS:
                errors.append(f"invalid op {op!r}")
            elif op in _NUMERIC_OPS and type(value) is not int:
                errors.append(f"{op} on {fact!r} needs an integer value")
            elif op in _ARRAY_OPS and type(value) is not list:
                errors.append(f"{op} on {fact!r} needs an array value")
            elif op == "contains_any" and any(type(item) is not str for item in value):
                errors.append("contains_any needs an array of strings")
            elif op != "is_missing" and (type(value) is dict or (type(value) is list and op not in _ARRAY_OPS)):
                errors.append(f"{op} on {fact!r} cannot take a {type(value).__name__} value")
            if type(fact) is str:
                leaves.append((fact, op, value))
            return
        group = [k for k in ("all", "any", "not") if k in keys]
        if len(keys) != 1 or not group:
            errors.append(f"bad condition object with keys {sorted(keys)}")
            return
        if groups + 1 > MAX_GROUP_DEPTH:
            errors.append(f"condition nesting exceeds {MAX_GROUP_DEPTH} levels")
            return
        if group[0] == "not":
            walk(node["not"], groups + 1)
        elif type(node[group[0]]) is not list:
            errors.append(f"{group[0]} needs an array")
        else:
            for child in node[group[0]]:
                walk(child, groups + 1)

    walk(condition, 0)
    if errors or not text:
        return errors

    values = [v for _, op, value in leaves if op != "is_missing" for v in _flatten(value)]
    quoted = _quoted_strings(text)
    for s in quoted:
        if s not in values:
            errors.append(f"quoted text value {s!r} is missing from the condition (copy it exactly)")
    numbers = _text_numbers(text)
    used_by_facts = set().union(*(_fact_numbers(f) for f, _, _ in leaves)) if leaves else set()
    int_values = [v for v in values if type(v) is int]
    for n in numbers:
        if n not in int_values and n not in used_by_facts and not any(type(v) is str and str(n) in v for v in values):
            errors.append(f"number {n} from the text is missing from the condition")
    for v in int_values:
        if v not in numbers:
            errors.append(f"number {v} is not in the text")
    lowered = _norm(text)
    for fact, op, value in leaves:
        if fact in ENUMS and op in ("eq", "neq", "in", "not_in"):
            for v in _flatten(value):
                if type(v) is str and v not in ENUMS[fact] and v not in quoted:
                    errors.append(f"{v!r} is not a value of {fact}; allowed: {sorted(ENUMS[fact])}")
        if fact in BOOL_FACTS and op in ("eq", "neq"):
            if type(value) is int and f"number {value}" not in lowered:
                errors.append(f"{fact} is a boolean: use true/false unless the text says 'the number {value}'")
    return errors


# Feature families whose rows differ ONLY in window (RL §2): any of these names with window N means the same
# count/sum; the table defines it under exactly one name, or not at all (then it is undefined, RL §1.6 item 5).
_WINDOW_FAMILIES = (
    (re.compile(r"^f\.out_(?:count|cnt)_(\d+)m$"), {**{n: f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)}, 60: "f.out_cnt_60m"}, "out_count"),
    (re.compile(r"^f\.failed(?:_logins)?_(\d+)m$"), {**{n: f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)}, 25: "f.failed_25m"}, "failed_logins"),
    (re.compile(r"^f\.out_sum_(\d+)m$"), {n: f"f.out_sum_{n}m" for n in (15, 30, 60, 90)}, "out_sum"),
)


def _canonical_fact(fact: Any) -> Any:
    """Deterministic fixes that need no second LLM call: a bare event path gets its event. prefix
    (counterparty.bank -> event.counterparty.bank); a window-family name maps to the table's name for that window,
    or to undefined: when the table has no such window (f.out_count_45m -> undefined:out_count_45m)."""
    if type(fact) is not str or fact in VALID_KEYWORDS:
        return fact
    if fact in VALID_EVENT_PATHS:
        return f"event.{fact}"
    for pattern, by_window, family in _WINDOW_FAMILIES:
        if m := pattern.match(fact):
            n = int(m.group(1))
            return by_window.get(n, f"undefined:{family}_{n}m")
    return fact


def _normalize(node: Any) -> Any:
    """Canonical fact names (above), and the null value an is_missing leaf ignores if the LLM left it out."""
    if type(node) is dict:
        if "fact" in node:
            node = {**node, "fact": _canonical_fact(node["fact"])}
            if node.get("op") == "is_missing" and "value" not in node:
                node["value"] = None
            return node
        return {k: _normalize(v) for k, v in node.items()}
    if type(node) is list:
        return [_normalize(x) for x in node]
    return node


def _parse_response(raw: str, texts: list[str]) -> tuple[dict[int, dict], dict[int, str]]:
    """Validated `when` per index, and an error message per failed index."""
    try:
        rows = json.loads(raw)["conditions"]
        if type(rows) is not list:
            raise TypeError
    except (json.JSONDecodeError, KeyError, TypeError, IndexError):
        return {}, {i: 'reply must be a JSON object {"conditions": [{"i": n, "when": ...}]}' for i in range(len(texts))}
    seen: dict[int, Any] = {}
    dup: set[int] = set()
    for row in rows:
        if type(row) is dict and type(row.get("i")) is int and 0 <= row["i"] < len(texts) and "when" in row:
            if row["i"] in seen:
                dup.add(row["i"])
            seen[row["i"]] = _normalize(row["when"])
    valid: dict[int, dict] = {}
    failed: dict[int, str] = {}
    for i in range(len(texts)):
        if i in dup:
            failed[i] = "more than one condition for this rule"
        elif i not in seen:
            failed[i] = "no condition returned for this rule"
        elif errors := validate_condition(seen[i], texts[i]):
            failed[i] = "; ".join(errors)
        else:
            valid[i] = seen[i]
    return valid, failed


def _gemini_timeout(n_texts: int) -> float:
    """~2.5 s for small rulesets; a little more for big ones (output length grows with the rule count)."""
    return min(llm.GEMINI_TIMEOUT_S + 0.3 * max(0, n_texts - 2), 3.5)


async def _compile_texts(texts: list[str], deadline: float) -> tuple[dict[int, dict], dict[int, str]]:
    """ONE provider call per attempt for all `texts`, at most 2 attempts (the 2nd only for the texts that failed
    validation, with the errors in the prompt). Returns (validated `when` by index, error by index)."""
    pending = list(range(len(texts)))
    compiled: dict[int, dict] = {}
    failed: dict[int, str] = {i: "compile budget exhausted" for i in pending}
    repair: list[str] | None = None
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (attempt and remaining < RETRY_MIN_S):
            break
        batch = [texts[i] for i in pending]
        try:
            raw = await llm.complete(build_prompt(batch, repair), remaining, gemini_timeout=_gemini_timeout(len(batch)))
        except llm.LLMError as error:
            return compiled, {i: f"LLM providers failed ({error})" for i in pending}
        valid, local_failed = _parse_response(raw, batch)
        for local, when in valid.items():
            compiled[pending[local]] = when
        failed = {pending[local]: msg for local, msg in local_failed.items()}
        if not failed:
            break
        repair = [f"rule [{local}]: {msg}" for local, msg in sorted(local_failed.items())]
        pending = [pending[local] for local in sorted(local_failed)]
    return compiled, failed


async def compile_conditions(texts: list[str], deadline: float) -> list[dict]:
    """Validated `when` for each text (one call per attempt); `deadline` is time.monotonic()-based. Raises CompileError."""
    compiled, failed = await _compile_texts(texts, deadline)
    if failed:
        raise CompileError("; ".join(f"[{i}] {msg}" for i, msg in sorted(failed.items()))[:500])
    return [compiled[i] for i in range(len(texts))]


# --- batching: texts wanted by concurrent compiles (several nights at once) share one LLM call ---------------

BATCH_WINDOW_S = 0.03
_TEXT_INFLIGHT: dict[str, asyncio.Future] = {}
_queue: list[str] = []
_queue_deadline = float("inf")
_flush_handle: asyncio.TimerHandle | None = None


def _reset_state() -> None:
    """Forget every cache and pending batch (tests)."""
    global _queue_deadline, _flush_handle
    _RULESET_CACHE.clear()
    _RULE_CACHE.clear()
    _INFLIGHT.clear()
    _TEXT_INFLIGHT.clear()
    _queue.clear()
    _queue_deadline, _flush_handle = float("inf"), None


def _request(texts: list[str], deadline: float) -> list[asyncio.Future]:
    """A future per text: an in-flight one if another compile already asked for it, else a new one in the next batch."""
    global _queue_deadline, _flush_handle
    loop = asyncio.get_running_loop()
    futures = []
    for text in texts:
        future = _TEXT_INFLIGHT.get(text)
        if future is None or future.get_loop() is not loop:
            future = loop.create_future()
            future.add_done_callback(lambda f: f.cancelled() or f.exception())   # never "exception not retrieved"
            _TEXT_INFLIGHT[text] = future
            _queue.append(text)
            _queue_deadline = min(_queue_deadline, deadline)
        futures.append(future)
    if _queue and _flush_handle is None:
        _flush_handle = loop.call_later(BATCH_WINDOW_S, _flush)
    return futures


def _flush() -> None:
    global _queue_deadline, _flush_handle
    texts, deadline = list(_queue), _queue_deadline
    _queue.clear()
    _queue_deadline, _flush_handle = float("inf"), None
    asyncio.ensure_future(_run_batch(texts, deadline))


async def _run_batch(texts: list[str], deadline: float) -> None:
    try:
        compiled, failed = await _compile_texts(texts, deadline)
    except Exception as error:                     # never leave a waiter hanging
        compiled, failed = {}, {i: type(error).__name__ for i in range(len(texts))}
    for i, text in enumerate(texts):
        future = _TEXT_INFLIGHT.pop(text, None)
        if i in compiled:
            _RULE_CACHE[text] = compiled[i]
            if future is not None and not future.done():
                future.set_result(compiled[i])
        elif future is not None and not future.done():
            future.set_exception(CompileError(failed.get(i, "not compiled")))


async def _compile_uncached(ruleset_json: dict) -> CompiledRuleset:
    deadline = time.monotonic() + COMPILE_BUDGET_S
    enabled = [rule for rule in ruleset_json["rules"] if rule["enabled"]]
    outcomes = [parse_outcome(rule["text"]) for rule in enabled]          # no LLM call can fix a bad outcome
    whens = {rule["text"]: _RULE_CACHE[rule["text"]] for rule in enabled if rule["text"] in _RULE_CACHE}
    misses = list(dict.fromkeys(rule["text"] for rule in enabled if rule["text"] not in whens))
    if misses:
        for text, future in zip(misses, _request(misses, deadline)):
            whens[text] = await asyncio.shield(future)                 # raises CompileError
    default = ruleset_json["default"]
    return CompiledRuleset(ruleset_json["version"], default["decision"], default["reason"], [
        CompiledRule(rule["id"], rule["priority"], True, whens[rule["text"]], *outcome)
        for rule, outcome in zip(enabled, outcomes)])


async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    """Compile the enabled rules (RL §1.1). Caches: exact ruleset, exact rule text. Concurrent compiles share
    in-flight work and batch their uncached texts into one LLM call. Raises CompileError."""
    key = json.dumps(ruleset_json, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if (cached := _RULESET_CACHE.get(key)) is not None:
        return cached
    future = _INFLIGHT.get(key)
    if future is None or future.get_loop() is not asyncio.get_running_loop():
        future = asyncio.ensure_future(_compile_uncached(ruleset_json))
        _INFLIGHT[key] = future
        future.add_done_callback(lambda f: _done(key, f))
    try:
        return await asyncio.shield(future)
    except CompileError:
        raise
    except (KeyError, TypeError) as error:       # a ruleset that is not RL §1.1-shaped
        raise CompileError("malformed ruleset") from error


def _done(key: str, future: asyncio.Future) -> None:
    if _INFLIGHT.get(key) is future:
        del _INFLIGHT[key]
    if not future.cancelled() and future.exception() is None:
        _RULESET_CACHE[key] = future.result()
