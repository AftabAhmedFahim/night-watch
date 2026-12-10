# Plan: 4 people, parallel, deadline 10:00 PM BST

Read `CLAUDE.md` (traps) and your section of `PRD.md` first. Edit only your own files. Shared contracts live in `app/types.py`.
Changing them needs a heads-up to everyone first. Each module must work alone, with its own tests, before integration.

## Timeline (BST)

| Time | Milestone |
|---|---|
| 6:30 | Skeleton deployed, `/health` live on the public HTTPS URL (D) |
| 7:45 | Each module works alone with its own tests passing |
| 8:30 | Integrated; Night 0 passes in the harness locally and on the deployed URL |
| 9:15 | Edge-case nights pass; **feature freeze** |
| 9:30 | Final deploy; record the deployed commit hash |
| 9:45 | Submit the form (URL, repo, video, commit hash) |
| 10:00 | Hard deadline. No commits or redeploys after it |

## Git workflow

Everyone commits small and often to `main`, only in their own files. Run `git pull --rebase` before each push. Don't force-push.
Run `pytest -q` before pushing. If you need a change in someone else's file, ask them.

---

## Person A: rule compiler

**Owns:** `app/rules/compiler.py`, `app/rules/prompt.py`, `app/rules/llm.py`, `tests/test_compiler.py`

**LLM decision (team-wide): free tiers only, no paid credits.**
- Primary: **Gemini Flash** (free tier), `GEMINI_API_KEY` and `GEMINI_MODEL`.
- Fallback: **Groq** (free tier, OpenAI-compatible `https://api.groq.com/openai/v1/chat/completions`), `GROQ_API_KEY` and `GROQ_MODEL`.
- **One LLM call per ruleset**: all rule texts that need compiling go in, and one JSON object with a condition per rule comes out.
- Temperature 0, JSON mode. Groq's `response_format: {"type":"json_object"}` needs a top-level object,
  so ask for `{"conditions": [{"i": 0, "when": {...}}, ...]}` rather than a bare array, and match each condition to its rule by `i`.

**Interfaces**
```python
# llm.py
class LLMError(Exception)                                       # both providers failed
async def complete(prompt: str, timeout: float) -> str          # Gemini, then Groq within `timeout`; raises LLMError
# compiler.py
class CompileError(Exception)
def parse_outcome(text: str) -> tuple[str, str, bool, bool]     # (decision, reason, freeze, stop)
async def compile_conditions(texts: list[str], deadline: float) -> list[dict]   # ONE call; validated `when` per text
async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset                # raises CompileError
```
(`compile_rule` in the current stub goes away; replace it with `compile_conditions`.)

**Approach**
- **Outcome by regex**, never the LLM: decision from "approve it" / "hold it" / "decline it"; reason from the 6 phrases
  (PRD §6 outcome table); freeze = "freeze the account" present; stop = "don't check any further rules" vs "keep checking the rest".
  Exactly one decision word and one reason phrase, or CompileError right away (no LLM call can fix it).
- **Conditions by one LLM call**: the prompt holds the full keyword table (PRD §6), the RL §1.7 conventions, the operator table,
  and the Night 0 rules (R-1 and R-2 texts with their RL §1.7 compiled conditions) as few-shot examples. Send the numbered rule texts
  and ask for the `when` of each, JSON only. Phrases with no keyword (e.g. "risk score", "out_count over 60 minutes") must map to a fact
  name outside the table, e.g. `"undefined.risk_score"`, never to the nearest real keyword.
- **Caches** (module-level dicts; store successes only):
  - per ruleset: `json.dumps(ruleset_json, sort_keys=True)` → CompiledRuleset. A hit needs no work at all.
  - per rule: exact text → validated `when`. Only texts that miss this cache go into the LLM call. If every text hits, there's no call.
  - Identical texts within one ruleset are sent once.
- Compile **enabled** rules only. Disabled rules never run and never contribute facts.
- **Validator**, run on every returned condition:
  - every fact is in the keyword table (incl. `event.<path>` of a real field), or is clearly marked undefined;
  - ops are valid, and value types fit the op (numbers for gt/gte/lt/lte, arrays for in/not_in/contains_any, strings in contains_any);
  - depth ≤ 5; exactly one condition per text sent;
  - **every number and every double-quoted string in the text appears as a value in the AST** (numbers that are part of a keyword,
    like the 10 in "in the 10 minutes before", count as used by `f.out_count_10m`).
  - Non-JSON or a wrong shape counts as a validation failure.
- **No double-compile cross-checking.** One call, then trust the validator.
- **Timing: total compile budget 6 s** (deadline = start + 6 s), inside the 8 s request limit.
  - Attempt 1: Gemini with a ~2.5 s timeout. On **429, timeout** or any other provider error (5xx, network), fall back
    **immediately** to Groq with the remaining budget, in the same request.
  - After a Gemini 429, skip Gemini for ~60 s and go straight to Groq (free-tier rate limits).
  - If validation fails, make attempt 2 (only the rules that failed, with the validator's error messages added to the prompt) through the
    same Gemini→Groq chain, if ≥ 1 s of budget is left.
  - **422 only if both providers fail, or validation fails twice**, or the budget runs out. Then raise CompileError.
- Never log keys, prompts with keys, or full provider error bodies (they can echo headers).

**Done when**
- [ ] Night 0 R-1 and R-2 (both rules in one call) compile to exactly the RL §1.7 JSON.
- [ ] `parse_outcome` handles outcome-first and outcome-last wording and every reason phrase.
- [ ] Validator rejects a missing number, a wrong op, an unknown keyword mapped to a real one.
- [ ] Gemini mocked to 429 or timeout gives a Groq answer in the same `compile_ruleset` call.
- [ ] Both providers mocked to fail gives CompileError in ≤ 6 s; validation failing twice gives CompileError.
- [ ] A second identical ruleset, or a ruleset whose texts are all cached, makes 0 LLM calls.
- [ ] No key in code, logs or git.

**Test cases**
- "...decline it as an account takeover, freeze the account, and don't check any further rules." gives (DECLINE, ACCOUNT_TAKEOVER, True, True)
- "hold it for the analysts as an account takeover, and keep checking the rest." gives (HOLD, ACCOUNT_TAKEOVER, False, False)
- "approve it with no fraud reason ..." gives (APPROVE, NONE, False, ...)
- "is none of these: \"BD\"" gives `not_in ["BD"]`; "is not equal to" gives neq; "it is not the case that ..." gives `not`
- "the number 1" gives the int `1` on a bool fact; "the string \"7000\"" gives the string `"7000"`
- "contains any of these, ignoring case: \"gift\", \"Invest\"" gives contains_any with the exact strings
- "one of an empty list of values, which is never true" gives `in []`; "all of an empty list of conditions ..." gives `{"all": []}`
- "failed to log in ... in the 25 minutes" gives `f.failed_25m`; "... in the 45 minutes" gives `f.failed_logins_45m`
- "outgoing payments ... in the 60 minutes" gives `f.out_cnt_60m`; "... 10 minutes" gives `f.out_count_10m`
- "aged 60 or more" gives `event.customer.age_band eq "60+"` (an enum value, not gte)
- A RULES_UPDATE that keeps one rule's text unchanged and adds a new rule: the LLM call contains only the new text
  (Night 0's R-ATO-02 is reworded in R-2, so it is a cache miss there: exact text only)
- LLM returns 1 condition for 2 texts gives a validation failure and then attempt 2

---

## Person B: features, facts and evaluator

**Owns:** `app/features.py`, `app/facts.py`, `app/rules/evaluator.py`, `tests/test_features.py`, `tests/test_facts.py`, `tests/test_evaluator.py`

**Interfaces**
```python
# features.py
FEATURES: dict[str, FeatureSpec]        # one row per keyword, {N} expanded
def compute(name: str, event: Event, history: list[Event]) -> Any   # value or MISSING
# facts.py
def builtin(name: str, event: Event, session: Session) -> Any
def resolve(name: str, event: Event, session: Session) -> Any       # event.* | built-in | f.* | MISSING
# evaluator.py
def eval_condition(cond: dict, get_fact) -> bool
def facts_read(compiled: CompiledRuleset) -> list[str]
def evaluate(compiled: CompiledRuleset, event: Event, session: Session) -> RuleResult
```

**Approach**
- `FEATURES` is pure data transcribed from PRD §6 (types, key, agg, window, field, filter, include_current, empty).
  One generic `compute` does the work. `agg` ∈ count | sum | max | distinct | mins_since | last_value.
- Key: `event.get(spec.key)` is MISSING → return MISSING. A past event counts only if `strict_eq(past.get(key), cur_key)`.
- Window: `t - W <= past.ts <= t`. mins_since: `int((t - last.ts).total_seconds() // 60)`.
- distinct: compare `(type(v), v)` so that `1` and `"1"` and `True` stay distinct.
- last_value: take the latest qualifying event; if its field is MISSING, return MISSING.
- Built-ins need the ledger: `account.balance` = `session.ledger.available(account_id)` **before** the event's money effect;
  `counterparty.confirmed_fraud` = payee in `session.ledger.fraud_payees`; `mins_since_beneficiary_add` scans history for BENEFICIARY_ADD of the
  same customer with `beneficiary.account_id == counterparty.account_id`; `first_seen_days` = `(ts.date() - date(first_seen)).days`.
- Evaluator: sort enabled rules by `(priority, id)` (Python str compare is codepoint order); evaluate each; on a match record id, decision and reason; if stop, break.
  Combine per PRD Open question 1. `freeze` = any matched DECLINE rule with freeze.
- `facts` = `{name: resolve(...) or None}` for `facts_read(compiled)` (non-event.*, enabled rules only), MISSING → `None`.
  Use the same value for evaluation and for `facts`, and compute each fact once per event.
- Strict types: `type(x) is bool`; numeric ops require `type(x) is int` (and the value too). Bools never compare equal to ints.

**Done when**
- [ ] Every keyword in PRD §6 has a FEATURES row (count them: 49 feature keywords after expanding {N}).
- [ ] Night 0 seq 6 gives facts `{f.mins_since_sim_swap:15, counterparty.is_new:true, f.out_count_10m:0, f.failed_logins_45m:2}`
      and matched `["R-ATO-03"]`, HOLD.
- [ ] Operator truth table tests pass, including the missing/neq/not_in/not cases.

**Test cases**
- `neq` on missing gives False; `not(neq on missing)` gives True; `is_missing` on null gives True; `not_in []` on a present fact gives True, on missing gives False
- `eq true` vs fact `1` gives False; `gte 5` on a bool fact gives False; `in [1, "1"]` on `"1"` gives True only via the string
- contains_any: "INVEST BONUS" vs ["invest"] gives True; fullwidth "Ｉnvest" vs ["invest"] gives False (NFC is not NFKC); NFC of composed vs decomposed "é"; `[""]` on "" gives True; on a non-string gives False
- Window edges: a past event at exactly t-W counts; at t-W-1s it doesn't
- `f.card_30m` on a TRANSFER gives MISSING (no card_id); `f.dev_big_60m` ignores MFS cash-outs (no device_id)
- `f.out_sum_30m` vs `f.out_sum_30m_inc` differ by the current amount; `f.payers_60m` vs `f.senders_to_cp_60m`
- `f.last_memo` when the latest transfer has memo null but an older one has a memo gives MISSING
- `txn.amount_pct_of_monthly_avg` with avg 0 gives amount*100; floor
- Ordering: priority tie broken by id codepoint ("R-10" < "R-9"); disabled rule skipped and its facts absent
- Stop rule matched gives later rules not evaluated, but their facts are still in `facts`

---

## Person C: validation and sequencer

**Owns:** `app/validation.py`, `app/sequencer.py`, `tests/test_validation.py`, `tests/test_sequencer.py`

**Interfaces**
```python
def validate(body: dict, store: SessionStore) -> tuple[int, str] | None
async def submit(session: Session, event: Event) -> tuple[int, dict]
```
Sequencer state is on `Session`: `lock`, `next_seq`, `stored: dict[int, StoredResponse]`, `given_up: set[int]`, `buffer`.

**Approach: validation** (PS §7, §8.4)
- Order: envelope (`session_id` str, `seq` int > 0, `type` str, `ts`, `received_at`) → UNKNOWN_TYPE → per-type required fields →
  UNKNOWN_SESSION (non-SESSION_START with no session) → UNKNOWN_ACCOUNT (money events' account_id; INTERNAL counterparty).
- Null = MISSING_FIELD, except `counterparty.first_seen` (date or null; the key is still required) and `memo` (absent/null OK).
- `type(x) is int` for ints (rejects `True`, `100.0`); amount > 0; enums exact; `parse_ts` for timestamps; `first_seen` strict `YYYY-MM-DD`.
- Nested blocks: missing/null sub-fields are MISSING_FIELD; a block that isn't an object is INVALID_FIELD.
- SESSION_START for an existing session is not an error here; the sequencer handles it (duplicate or mismatch).

**Approach: sequencer** (PS §6, §6.2, §8.4, RL §1.8)
- Duplicate: `seq in stored` → payload equal excluding `received_at` gives the stored (status, body); else 409 PAYLOAD_MISMATCH.
  If the seq is buffered/pending, the duplicate awaits the same future and gets the same answer (or a mismatch).
- `seq in given_up` → 409 STALE_SEQ. Also `seq < next_seq` and not stored → STALE_SEQ.
- `seq == next_seq` → `pipeline.process`, store the result **including 422**, `next_seq += 1`, then drain the buffer.
- `seq > next_seq` → buffer with a future; if `next_seq` hasn't arrived after `config.gap_timeout_ms`, add it to `given_up`,
  advance, and drain. Repeat for consecutive gaps. Never run the timer while `next_seq` is being processed (e.g. a slow compile).
- A 400 never reaches here. A seq that got a 400 is still "not arrived".
- Hold the session lock while processing, so a rush on one account is applied strictly in seq order. Different sessions run in parallel.
- Each request must answer within 8 s: a buffered request waits ≤ gap_timeout per missing seq.

**Done when**
- [ ] Every row of the PS §8.4 table has a test.
- [ ] Out-of-order [4,3] gives both processed in order 3,4.
- [ ] Missing seq gives later events answered ~1.5 s later, and a late copy gives STALE_SEQ.
- [ ] Duplicate before and after processing gives an identical body; a duplicate after a RULES_UPDATE still gets the old answer.

**Test cases**
- body `[]` / `"x"` / bad bytes gives MALFORMED_JSON (main.py); `amount: 100.0`, `amount: true`, `amount: 0` give INVALID_FIELD
- `ts: "2026-12-10T22:30:00+0600"` / `"...Z"` / `"2026-12-10 22:30:00+06:00"` / `"2026-13-10T..."` give INVALID_FIELD
- `counterparty.first_seen: null` is valid; `counterparty` without the `first_seen` key gives MISSING_FIELD; `memo: null` is valid
- `customer.segment: null` gives MISSING_FIELD; `rail: "SWIFT"` gives INVALID_FIELD; `type: "FOO"` gives UNKNOWN_TYPE
- LOGIN for an unknown session gives UNKNOWN_SESSION; TRANSFER INTERNAL to `A-999` gives UNKNOWN_ACCOUNT; X- payee on NPSB is fine
- 400 on seq 3 then a valid seq 3 gives it processed normally; 422 RULES_UPDATE duplicate gives 422 again
- Same seq, different received_at only gives a duplicate (replay); a different amount gives PAYLOAD_MISMATCH

---

## Person D: pipeline, ledger, integration

**Owns:** `app/pipeline.py`, `app/ledger.py`, `app/main.py`, `app/session.py`, `harness/`, `Dockerfile`, `README.md`, deploy, video,
`tests/test_pipeline.py`, `tests/test_ledger.py`, `tests/test_smoke.py`

**Interfaces**
```python
async def process(session: Session, event: Event) -> tuple[int, dict]
class Ledger: open, available, credit, debit, reserve, hour_key, capacity_left, use_capacity, apply_verdict, freeze
```

**Approach**
- SESSION_START: set `session.config`, `ledger.open(config)`, compile. On CompileError, use
  `CompiledRuleset(version, default.decision, default.reason, rules=[])` and answer 422.
- RULES_UPDATE: compile; success replaces `session.ruleset`; failure answers 422 and keeps the old one.
- Money events: PS §10.2 steps 1–7 exactly (PRD §4). Evaluate rules **before** applying the money effect (account.balance = before).
- Capacity key = `ts.strftime("%Y-%m-%dT%H")` (ts is always +06:00). Check capacity **after** the rules say HOLD; use it only for a final HOLD.
- INTERNAL APPROVE credits the receiver now; an INTERNAL HOLD stores `internal_to` and credits on LEGIT.
- ANALYST_VERDICT: look up the stored response of `ref_seq`; money effect only for an open hold. FRAUD on any stored TRANSFER payload
  adds its payee to `fraud_payees` (even if we approved or declined it). Plain ACK.
- Append every processed valid event (incl. 422 and non-money) to `session.history` **after** computing its own features.
- Explanation template: `"{DECISION} by {ids or 'default'} ({reasons}); facts: k=v, ..."` (JSON-style values, `true`/`null`).
- Deploy: single worker; a host that keeps the process alive (no scale-to-zero that would wipe state mid-night); a keep-alive pinger on `/health`.
  Set GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, GROQ_MODEL on the host. Record the deployed commit hash.

**Done when**
- [ ] Night 0 passes 7/7 locally and against the deployed URL.
- [ ] Ledger tests: hold then FRAUD gives balance restored; hold then LEGIT keeps it debited; INTERNAL credit timing; freeze then money in still credits.
- [ ] Capacity: N+1 HOLDs in one hour gives the last one APPROVE with HOLD_CAPACITY_EXCEEDED and matched_rules kept; the next hour resets.
- [ ] README: setup, stack, AI tools used, credits. Video recorded.

**Test cases**
- Balance 1000, TRANSFER 1000 is OK (not lower); 1001 gives INSUFFICIENT_FUNDS with `matched_rules: []` and no facts
- HOLD reserves: balance_after = available - amount; a second transfer sees the reduced available balance
- Frozen account: TRANSFER gives ACCOUNT_FROZEN; SALARY_CREDIT gives APPROVE and a credit
- DECLINE without a freeze rule gives `actions: []`; with one gives the FREEZE action and the next money-out gives ACCOUNT_FROZEN
- Verdict for a seq that was given up / not yet processed / a LOGIN gives ACK and no effect
- Failed SESSION_START compile gives 422; a later TRANSFER gets the default decision with `matched_rules: []`

---

## Integration (8:00–8:30, D leads)
1. Replace the stubs in the call chain; run `pytest -q`.
2. `python harness/replay.py http://127.0.0.1:8000 docs/Night_Watch_Night_0.json` gives 7/7.
3. Each owner writes one edge-case night JSON in `harness/nights/` (same format as Night 0) for their area: duplicates, a gap and late copy,
   capacity, verdicts, freeze, 400s. Replay all of them.
4. Deploy and replay Night 0 against the public URL.
