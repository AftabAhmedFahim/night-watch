"""English ruleset -> CompiledRuleset. Owner: Person A.

Outcome (decision, reason, freeze, stop) is regex-parsed from the text, never asked of the LLM.
Conditions come from ONE LLM call per ruleset (only texts not already cached), then a strict validator.
A second attempt is made only for the rules that failed validation, with the validator's errors in the prompt.
Spec: RL §1.1-§1.8, §2.
"""
from __future__ import annotations

import asyncio
import itertools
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


# --- canonical feature names (RL §2) -------------------------------------------------------------
# Families whose rows differ only in window and in whether the current event counts. The table names them
# irregularly (the traps), so an invented name is mapped by MEANING: (family, window, current counts) -> the one
# real keyword, or undefined:<name> when the table has no such row (RL §1.6 item 5). Real keywords are never changed.

_ALIASES: dict[tuple[str, int, bool], str] = {
    **{("out_count", n, False): f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)},
    ("out_count", 60, False): "f.out_cnt_60m",
    **{("failed_logins", n, False): f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)},
    ("failed_logins", 25, False): "f.failed_25m",
    ("card_count", 5, False): "f.card_cnt_5m",
    ("card_count", 10, False): "f.card_count_10m",
    ("card_count", 15, False): "f.card_txn_15m",
    ("card_count", 30, False): "f.card_30m",
    **{("out_sum", n, False): f"f.out_sum_{n}m" for n in (15, 30, 60, 90)},
    ("out_sum", 30, True): "f.out_sum_30m_inc",
    ("senders", 15, True): "f.senders_15m",
    ("senders", 30, True): "f.cp_senders_30m",
    ("senders", 60, True): "f.senders_to_cp_60m",
    ("senders", 60, False): "f.payers_60m",
}
_FAMILY_PATTERNS = (   # (family, invented-name pattern, does "current counts" distinguish rows in this family?)
    ("out_count", re.compile(r"^f\.out_(?:count|cnt|txn_count|txns|payments?)_(\d+)m(_inc)?$"), False),
    ("failed_logins", re.compile(r"^f\.(?:failed|failed_logins?|fail(?:ed)?_login(?:s)?|login_fail(?:s|ures)?)_(\d+)m(_inc)?$"), False),
    ("card_count", re.compile(r"^f\.card(?:_cnt|_count|_txn|_txns|_txn_count|s)?_(\d+)m(_inc)?$"), False),
    ("out_sum", re.compile(r"^f\.out_sum_(\d+)m(_inc)?$"), True),
    ("senders", re.compile(r"^f\.(?:senders|cp_senders|senders_to_cp|payers|cp_payers|payers_to_cp)_(\d+)m(_inc)?$"), True),
)
# The desk says when the current event counts ("including this one", "this transfer also counts", ...).
_CURRENT_COUNTS_RE = re.compile(
    r"\b(?:includ\w*|count\w*|plus)\s+(?:this|the current)\b"
    r"|\b(?:this|the current)(?:\s+(?:one|event|transfer|payment|cash-out))?\s+(?:also\s+)?(?:counts?|included|too|as well)\b",
    re.IGNORECASE)


def _canonical_fact(fact: Any, text: str = "") -> Any:
    """Deterministic fixes that need no second LLM call: a bare event path gets its event. prefix
    (counterparty.bank -> event.counterparty.bank); an invented window-family name maps through _ALIASES."""
    if type(fact) is not str or fact in VALID_KEYWORDS:
        return fact
    if fact in VALID_EVENT_PATHS:
        return f"event.{fact}"
    for family, pattern, current_matters in _FAMILY_PATTERNS:
        if m := pattern.match(fact):
            n = int(m.group(1))
            current = current_matters and bool(m.group(2) or _CURRENT_COUNTS_RE.search(text))
            if (real := _ALIASES.get((family, n, current))) is not None:
                return real
            suffix = ("_inc" if current else "_excl") if current_matters else ""
            return f"undefined:{family}_{n}m{suffix}"
    return fact


def _normalize(node: Any, text: str = "") -> Any:
    """Canonical fact names (above), and the null value an is_missing leaf ignores if the LLM left it out."""
    if type(node) is dict:
        if "fact" in node:
            node = {**node, "fact": _canonical_fact(node["fact"], text)}
            if node.get("op") == "is_missing" and "value" not in node:
                node["value"] = None
            return node
        return {k: _normalize(v, text) for k, v in node.items()}
    if type(node) is list:
        return [_normalize(x, text) for x in node]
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
            seen[row["i"]] = _normalize(row["when"], texts[row["i"]])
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


# --- LLM attempts -----------------------------------------------------------------------------------

def _try_timeout(n_texts: int) -> float:
    """First-try cap for a provider that still has a fallback: ~2.5 s, a little more for big rulesets."""
    return min(llm.FIRST_TRY_S + 0.3 * max(0, n_texts - 2), 3.5)


async def _attempt(texts: list[str], deadline: float, repair: list[str] | None
                   ) -> tuple[dict[int, dict], dict[int, str], bool]:
    """ONE provider call for `texts`. Returns (valid by index, errors by index, providers_failed)."""
    try:
        raw = await llm.complete(build_prompt(texts, repair), deadline - time.monotonic(),
                                 try_timeout=_try_timeout(len(texts)))
    except llm.LLMError as error:
        return {}, {i: f"LLM providers failed ({error})" for i in range(len(texts))}, True
    valid, failed = _parse_response(raw, texts)
    return valid, failed, False


async def _compile_texts(texts: list[str], deadline: float, groups: list[int] | None = None
                         ) -> tuple[dict[int, dict], dict[int, str]]:
    """Attempt 1: ONE call for all `texts`. Attempt 2 (if >= RETRY_MIN_S left): only the texts that failed validation,
    with the errors in the prompt, as one call per requesting group, so one session's bad rule (or a reply it broke)
    never fails another session's rules. Returns (validated `when` by index, error by index)."""
    if deadline - time.monotonic() <= 0:
        return {}, {i: "compile budget exhausted" for i in range(len(texts))}
    compiled, failed, providers_down = await _attempt(texts, deadline, None)
    if not failed or providers_down or deadline - time.monotonic() < RETRY_MIN_S:
        return compiled, failed
    by_group: dict[int, list[int]] = {}
    for i in sorted(failed):
        by_group.setdefault(groups[i] if groups else 0, []).append(i)

    async def retry(indices: list[int]) -> None:
        sub = [texts[i] for i in indices]
        repair = [f"rule [{local}]: {failed[i]}" for local, i in enumerate(indices)]
        valid, again, _ = await _attempt(sub, deadline, repair)
        for local, i in enumerate(indices):
            if local in valid:
                compiled[i] = valid[local]
                failed.pop(i)
            else:
                failed[i] = again[local]

    await asyncio.gather(*(retry(indices) for indices in by_group.values()))
    return compiled, failed


async def compile_conditions(texts: list[str], deadline: float) -> list[dict]:
    """Validated `when` for each text (one call per attempt); `deadline` is time.monotonic()-based. Raises CompileError."""
    compiled, failed = await _compile_texts(texts, deadline)
    if failed:
        raise CompileError("; ".join(f"[{i}] {msg}" for i, msg in sorted(failed.items()))[:500])
    return [compiled[i] for i in range(len(texts))]


# --- batching: texts wanted by concurrent compiles (several nights at once) share one LLM call ---------------
# Isolation: each compile is a group. A failure is only ever reported for the texts that failed; a compile that
# joined another group's in-flight text and saw it fail re-requests it on its own while budget is left.

BATCH_WINDOW_S = 0.03
_TEXT_INFLIGHT: dict[str, asyncio.Future] = {}
_queue: list[tuple[str, int]] = []
_queue_deadline = float("inf")
_flush_handle: asyncio.TimerHandle | None = None
_groups = itertools.count()


def _reset_state() -> None:
    """Forget every cache and pending batch (tests)."""
    global _queue_deadline, _flush_handle
    _RULESET_CACHE.clear()
    _RULE_CACHE.clear()
    _INFLIGHT.clear()
    _TEXT_INFLIGHT.clear()
    _queue.clear()
    _queue_deadline, _flush_handle = float("inf"), None


def _request(texts: list[str], deadline: float) -> list[tuple[asyncio.Future, bool]]:
    """(future, owned) per text: an in-flight future if another compile already asked for the text (owned=False),
    else a new one queued for the next batch under this call's group (owned=True)."""
    global _queue_deadline, _flush_handle
    loop = asyncio.get_running_loop()
    group = next(_groups)
    out = []
    for text in texts:
        future = _TEXT_INFLIGHT.get(text)
        if future is not None and future.get_loop() is loop and not future.done():
            out.append((future, False))
            continue
        future = loop.create_future()
        future.add_done_callback(lambda f: f.cancelled() or f.exception())   # never "exception not retrieved"
        _TEXT_INFLIGHT[text] = future
        _queue.append((text, group))
        _queue_deadline = min(_queue_deadline, deadline)
        out.append((future, True))
    if _queue and _flush_handle is None:
        _flush_handle = loop.call_later(BATCH_WINDOW_S, _flush)
    return out


def _flush() -> None:
    global _queue_deadline, _flush_handle
    entries, deadline = list(_queue), _queue_deadline
    _queue.clear()
    _queue_deadline, _flush_handle = float("inf"), None
    asyncio.ensure_future(_run_batch(entries, deadline))


async def _run_batch(entries: list[tuple[str, int]], deadline: float) -> None:
    texts = [text for text, _ in entries]
    try:
        compiled, failed = await _compile_texts(texts, deadline, [group for _, group in entries])
    except Exception as error:                     # never leave a waiter hanging
        compiled, failed = {}, {i: type(error).__name__ for i in range(len(texts))}
    for i, text in enumerate(texts):
        future = _TEXT_INFLIGHT.get(text)
        if i in compiled:
            _RULE_CACHE[text] = compiled[i]
        if future is not None and not future.done():
            if _TEXT_INFLIGHT.get(text) is future:
                del _TEXT_INFLIGHT[text]
            if i in compiled:
                future.set_result(compiled[i])
            else:
                future.set_exception(CompileError(failed.get(i, "not compiled")))


async def _conditions(texts: list[str], deadline: float) -> dict[str, dict]:
    """Validated `when` per text, via the batcher. Raises CompileError for a text this compile cannot get."""
    out: dict[str, dict] = {}
    pending = [(text, *pair) for text, pair in zip(texts, _request(texts, deadline))]
    results = await asyncio.gather(*(asyncio.shield(future) for _, future, _ in pending), return_exceptions=True)
    retry = []
    for (text, _, owned), result in zip(pending, results):
        if not isinstance(result, BaseException):
            out[text] = result
        elif owned or not isinstance(result, CompileError):
            raise result
        else:
            retry.append(text)                       # another compile's batch failed it: try once on our own
    if retry:
        if deadline - time.monotonic() < RETRY_MIN_S:
            raise CompileError("shared compile failed and no budget left to retry")
        futures = [future for future, _ in _request(retry, deadline)]
        for text, when in zip(retry, await asyncio.gather(*(asyncio.shield(f) for f in futures))):
            out[text] = when
    return out


async def _compile_uncached(ruleset_json: dict) -> CompiledRuleset:
    deadline = time.monotonic() + COMPILE_BUDGET_S
    enabled = [rule for rule in ruleset_json["rules"] if rule["enabled"]]
    outcomes = [parse_outcome(rule["text"]) for rule in enabled]          # no LLM call can fix a bad outcome
    whens = {rule["text"]: _RULE_CACHE[rule["text"]] for rule in enabled if rule["text"] in _RULE_CACHE}
    misses = list(dict.fromkeys(rule["text"] for rule in enabled if rule["text"] not in whens))
    if misses:
        whens.update(await _conditions(misses, deadline))
    default = ruleset_json["default"]
    return CompiledRuleset(ruleset_json["version"], default["decision"], default["reason"], [
        CompiledRule(rule["id"], rule["priority"], True, whens[rule["text"]], *outcome)
        for rule, outcome in zip(enabled, outcomes)])


async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    """Compile the enabled rules (RL §1.1). Caches: exact ruleset, exact rule text. Concurrent compiles share
    in-flight work and batch their uncached texts into one LLM call, isolated per compile. Raises CompileError."""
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
