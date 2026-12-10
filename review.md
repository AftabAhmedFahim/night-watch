# Review checklists

Tick each box before saying a module is done. PS = Problem Statement, RL = Rule Language.

## A: compiler (`app/rules/`)
- [ ] Outcome parsed by regex from the fixed words only (RL §1.7, §2). The LLM never decides decision/reason/freeze/stop.
- [ ] freeze is true only when "freeze the account" is said, and only on DECLINE (RL §1.2).
- [ ] stop is always found ("don't check any further rules" / "keep checking the rest"), otherwise CompileError.
- [ ] The prompt contains the full keyword table, the RL §1.7 conventions and the Night 0 few-shot. Temperature 0, JSON only.
- [ ] Validator: known keywords or explicit undefined; valid ops; value types; depth ≤ 5; every number and quoted string from the text is in the AST.
- [ ] Lookalikes map right: failed_25m vs failed_logins_Nm, out_cnt_60m vs out_count_Nm, out_sum_30m vs out_sum_30m_inc, payers vs senders (RL §2).
- [ ] Undefined windows/things ("in the 60 minutes" for out_count, "risk score") map to a missing fact, not to a near keyword (RL §1.6 item 5).
- [ ] Type naming respected: "the number 1" → int, "the string \"7000\"" → str (RL §1.7).
- [ ] Parallel compile, one retry, ~5 s LLM timeout, cache by exact text; worst case well under 8 s (RL §1.8).
- [ ] No API key in code, logs, errors or git.

## B: features, facts, evaluator
- [ ] Every feature row matches the RL §2 table: types, key, window, filter, aggregation, current-counts, empty value.
- [ ] Missing key on the current event → missing; past event without the key never counts (RL §1.6 item 3).
- [ ] Window `[t-W, t]` inclusive; mins_since floored; history = processed valid non-duplicate events in seq order (RL §1.6).
- [ ] last_value features return missing when the *latest* qualifying event lacks the field.
- [ ] distinct counts treat different types as different values.
- [ ] Built-ins: money-out only / TRANSFER only scope respected; account.balance is the available balance *before* the event (RL §1.5).
- [ ] Operators: strict types (`type(x) is bool`), missing → false for all but is_missing (incl. neq, not_in), not flips (RL §1.4).
- [ ] contains_any: NFC + lower on both sides, non-string fact false, `""` matches, `[]` false.
- [ ] Ordering by (priority, id codepoint), disabled skipped, stop honoured, default on no match (RL §1.2).
- [ ] facts = all non-event.* facts of all enabled rules, null for missing; nothing from disabled rules (PS §8.2).

## C: validation, sequencer
- [ ] Every PS §8.4 code reachable with the right status; MALFORMED_JSON for non-object JSON too.
- [ ] Null → MISSING_FIELD, except counterparty.first_seen and memo (PS §7.3, §7.6).
- [ ] Ints via `type(x) is int` (no bools, no floats); amount > 0; enums exact; strict timestamps (PS §7.2, §7.4).
- [ ] UNKNOWN_SESSION / UNKNOWN_ACCOUNT (incl. INTERNAL counterparty) (PS §8.4).
- [ ] 400 stores nothing and doesn't take the turn; 422 is stored and takes the turn (PS §8.4, RL §1.8).
- [ ] Duplicates replay the stored body, ignoring received_at; pending duplicates share the answer; mismatches → 409 (PS §6).
- [ ] Gap timer = config.gap_timeout_ms, starts only while next_seq is absent; late copy → 409 STALE_SEQ (PS §6.2).
- [ ] Per-session lock; sessions independent; no request blocks > 8 s (PS §12).

## D: pipeline, ledger, main
- [ ] Steps 1–7 in order; steps 2/3 have empty matched_rules/actions and are stored (PS §10.2).
- [ ] Money in credited even when frozen; APPROVE debits; HOLD reserves; DECLINE nothing (PS §10.1).
- [ ] Capacity per Dhaka hour of ts; only final HOLDs use it; never returned (PS §10.3).
- [ ] HOLD→APPROVE at step 5: reason_codes `["HOLD_CAPACITY_EXCEEDED"]`, matched_rules unchanged, amount debited.
- [ ] Freeze only on final DECLINE with a matched freeze rule; permanent (PS §10.2 step 6, §10.5).
- [ ] Verdicts: open HOLD only; FRAUD releases, LEGIT captures and credits INTERNAL receiver; FRAUD on any TRANSFER marks the payee (PS §10.4).
- [ ] Failed SESSION_START compile → night exists with default-only ruleset; failed RULES_UPDATE keeps the old one (RL §1.8).
- [ ] balance_after on every money event (available after); explanation from a template; facts only when step 4 ran (PS §8.2).
- [ ] Non-money events → exact plain ACK.

## Integration
- [ ] `pytest -q` green on a fresh clone.
- [ ] Night 0 replay 7/7 locally.
- [ ] Edge-case nights in `harness/nights/` pass: out-of-order, duplicates (before/after processing, after a RULES_UPDATE), gap + late copy,
      400 then valid resend, 422 then duplicate, capacity overflow, verdicts FRAUD/LEGIT/INTERNAL, freeze + money in, two sessions interleaved.
- [ ] Rush: 30 concurrent requests to one account never overdraw; balances match a sequential run.
- [ ] Slowest request < 8 s (harness prints ms), including a RULES_UPDATE with a cold cache.
- [ ] Ints > 2^32 survive end to end.

## Pre-submission (by 9:45 PM)
- [ ] `GET <public https url>/health` → `{"status":"ok"}` with 200.
- [ ] Night 0 passes against the **deployed** URL.
- [ ] Deployed with **one** worker; host won't scale to zero or restart mid-evaluation; keep-alive pinger on /health running.
- [ ] LLM env vars set on the host; `.env` not in git; `git log -p | grep -i key` is clean.
- [ ] README lists setup, stack, AI tools used (assistants and the LLM), and every library/API credited.
- [ ] Repo shared with the organizers or made public **after 10:00 PM** (private during the round).
- [ ] Deployed commit hash recorded and submitted.
- [ ] Explanation video recorded and linked.
- [ ] Form submitted: base URL, repo, video. No commits or redeploys after 10:00 PM; the service stays up until 12 Dec 10:00 PM (rulebook: unchanged until 14 Dec 10:00 PM).
