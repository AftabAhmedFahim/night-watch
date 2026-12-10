# Night Watch — team rules

Night Watch is our entry to the RUET Byte City AI Hackathon preliminary (deadline **10 Dec 2026, 10:00 PM BST**).
It is a real-time fraud rule engine behind two HTTP endpoints, `GET /health` and `POST /decide`. The grader streams
simulated banking nights (one `session_id` each) with messy delivery: out of order, duplicated, late or lost.
For each event we put it in seq order, keep the night's ledger (balances, holds, freezes), compile the live English
ruleset into the condition JSON of Rule Language §1.1 (an LLM writes the conditions), evaluate it, and return the one
correct response. The spec in `docs/` is the source of truth. `PRD.md` distils it, `plan.md` says who does what,
and `review.md` holds the checklists.

Spec refs: **PS §n** = `docs/Night_Watch_Problem_Statement.pdf`, **RL §n** = `docs/Night_Watch_Rule_Language.pdf`.

## Commands

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # (Linux/mac: .venv/bin/...)
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1         # run (ONE worker)
pytest -q                                                                     # tests
python harness/replay.py http://127.0.0.1:8000 docs/Night_Watch_Night_0.json  # replay a night, diff every field
```

Copy `.env.example` to `.env` and set `GEMINI_API_KEY`, `GEMINI_MODEL`, `GROQ_API_KEY`, `GROQ_MODEL`. Never commit `.env`, and never print a key.

## Module map

| File | Owner | Does |
|---|---|---|
| `app/types.py` | shared | MISSING, Event, Session, Account, CompiledRule(set), RuleResult, StoredResponse, ack(), error_body(), parse_ts() |
| `app/rules/compiler.py`, `prompt.py`, `llm.py` | **A** | English ruleset → CompiledRuleset; the only LLM call site |
| `app/features.py`, `app/facts.py`, `app/rules/evaluator.py` | **B** | f.* features, built-in facts, condition evaluation, rule ordering, facts collection |
| `app/validation.py`, `app/sequencer.py` | **C** | 400 errors; in-order processing, duplicates, 409s, gap timer |
| `app/pipeline.py`, `app/ledger.py`, `app/main.py`, `app/session.py`, `harness/`, deploy, README | **D** | PS §10.2 steps 1–7, money, holds, verdicts, freeze, wiring, deploy |

Call chain: `main.decide` → `validation.validate` → `sequencer.submit` → `pipeline.process` → (`compiler.compile_ruleset` | `evaluator.evaluate` → `facts.resolve` → `features.compute`).

## Hard rules

1. **Follow the spec exactly.** Never add our own fraud checks or "sensible" extras (RL §1.6 Street Tip). When the
   spec is silent, add it to PRD.md "Open questions" and tell the team. Don't guess silently.
2. **Single worker, single process.** All state is in memory per `session_id`. No DB, and no `--workers N`.
3. **Edit only your own files.** Shared contracts change only in `app/types.py`, and only after telling the team.
4. Don't copy Night 0's expected answers into app code. Night 0 is only for tests and the harness.
5. Commit small and often to `main`, only your files, and run `git pull --rebase` before every push.
6. **LLM: free tiers only, no paid credits.** Gemini Flash first; on 429 or timeout, fall back immediately to Groq (OpenAI-compatible)
   in the same request. **One call per ruleset** (all uncached rule texts in, one condition per rule out). Outcome
   (decision/reason/freeze/stop) is always regex-parsed, never from the LLM. Cache by exact text, per ruleset and per rule. No
   double-compile cross-check: the validator is the safety net. 422 only if both providers fail or validation fails twice.
   Details: plan.md, Person A.

## Critical traps (read before coding)

- **bool is an int in Python.** `isinstance(True, int)` is True. Use `type(x) is int` / `type(x) is bool` everywhere:
  validation, operators, `eq`/`in` element matching, and strict equality. `{"op":"eq","value":1}` never matches `true`. (RL §1.4)
- **Missing facts:** for every op except `is_missing`, a missing/null/wrong-type fact makes the leaf **false**. That
  includes `neq` and `not_in`. `not` then flips it to true, which is intended. (RL §1.4)
- `all []` = true, `any []` = false. `in []` = false, `not_in []` = true. `contains_any []` = false. (RL §1.3, §1.4)
- **contains_any**: NFC-normalize **and** lower-case both sides, substring match, and the fact must be a string.
  An empty-string element matches any present string. (RL §1.4)
- **Unknown keyword or window = missing.** `f.out_count_60m`, `f.failed_logins_25m` and `f.out_sum_45m` don't exist,
  and "risk score" doesn't exist. Never compute them. (RL §1.6 item 5, §2)
- **Lookalike features. Read the keyword table row, not the name:** (RL §2)
  - `f.failed_25m` (window 25) vs `f.failed_logins_{20,30,45,60}m`.
  - `f.out_cnt_60m` (window 60) vs `f.out_count_{10,15,20,25,30}m`.
  - `f.out_sum_30m` (current event excluded) vs `f.out_sum_30m_inc` (**current counts**).
  - `f.payers_60m` (current excluded) vs `f.senders_to_cp_60m` (**current counts**). The same applies to `f.senders_15m`
    and `f.cp_senders_30m`, where current counts. `f.agents_90m` and `f.card_max_120m` also count the current event.
- **Feature key:** if the current event has no value at the key (e.g. no `card_id` on a TRANSFER), the feature is
  **missing**, not 0. A past event with no value at the key never counts, so MFS cash-outs have no `device_id`. (RL §1.6)
- `f.last_memo` / `f.last_out_memo` / `f.last_reset_method` / `f.new_device`: take the **latest** qualifying event;
  if *that* event lacks the field, the result is missing. Don't fall back to an older one. (RL §2)
- **facts** = every non-`event.*` fact read by **any enabled** rule of the live ruleset (even rules not reached
  because of a stop), with `null` when missing. Leave out disabled rules' facts and `event.*`. (PS §8.2)
- **Duplicates** get the **stored** response, even if rules changed since. Compare payloads **excluding
  `received_at`**. A different payload gives 409 PAYLOAD_MISMATCH. A duplicate of a still-pending seq waits for the same answer. (PS §6, §8.4)
- **400 does not take its seq's turn** (nothing stored, the grader may resend a valid one). **422 does** take its turn,
  and a duplicate gets the same 422. (PS §8.4, RL §1.8)
- **Gap timeout 1500 ms** (`config.gap_timeout_ms`): give up the missing seq and move on. A late copy (≥4 s later)
  gets 409 STALE_SEQ. The timer must not run while `next_seq` is still being processed. (PS §6.2, §8.4)
- **Hold capacity** is counted per **Dhaka-clock hour of the event's `ts`** (not wall clock). Only a *final* HOLD uses
  it. A HOLD turned into APPROVE at step 5 does not, and resolving a hold never gives capacity back. (PS §10.3)
- **Money in is always credited, even to a frozen account.** (PS §10.1, §10.5)
- **INTERNAL transfer** credits the receiving A- account on APPROVE, or later on a LEGIT verdict for its hold. A FRAUD
  verdict releases the hold. (PS §10.1, §10.4)
- **A FRAUD verdict on any TRANSFER** marks its payee as `counterparty.confirmed_fraud = true` for later transfers,
  whatever we decided on it. A verdict for a non-HOLD, an already-resolved, given-up, future or non-money seq has no money effect. (PS §10.4)
- `counterparty.first_seen` may be `null` (the key is required). `memo` may be absent or null. **Any other required field
  that is null is MISSING_FIELD.** (PS §7.3, §7.6, §8.4)
- **Timestamps are strict**: `YYYY-MM-DDTHH:MM:SS+06:00` only. Use `app.types.parse_ts`. (PS §7.2)
- **explanation** comes from a template (e.g. `HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ...`), never from the LLM. It is not graded, but it is required on money events. (PS §8.2)
- **8 s per request, including rule compilation** and time spent waiting in the sequencer buffer. The whole compile
  (both providers, both attempts) has a **6 s budget**. Cache hits make no LLM call. (PS §12, RL §1.8)
- **Integers may exceed 32 bits.** Python ints are fine, but never round-trip through float. Reject float amounts (`100.0`). (RL §1.4)
- Steps 2/3 responses (frozen / insufficient funds) have `matched_rules: []` and `actions: []`, and are stored. Step 5 keeps
  `matched_rules` but sets reason_codes to `["HOLD_CAPACITY_EXCEEDED"]`. (PS §10.2)
- `balance_after` = **available** balance after the event (a HOLD lowers it). Money events only. (PS §8.2, §10.1)
