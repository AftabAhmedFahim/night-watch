# Night Watch: requirements (distilled from the spec)

Source of truth: `docs/`. **PS** = Problem Statement, **RL** = Rule Language. If this file and the PDFs disagree, the PDFs win.

## 1. API contract (PS §5, §6)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/health` | 200 `{"status":"ok"}`. The grader waits up to 90 s before the first night. |
| POST | `/decide` | One event in (JSON), one response out (JSON), synchronous, within 8 s. |

How the grader treats replies (PS §5.1):
- **200 with a valid body**: compared field by field with the expected response.
- **400/409 with an error body**: correct only if that error with that code is expected.
- **422 COMPILATION_FAILED**: allowed only on SESSION_START / RULES_UPDATE. The night goes on, but that event's checks fail.
- **Any other status or a non-JSON body**: every check on the event fails.
- **No response in 8 s**: every check fails and the event has **no effect on money**.
- **Server down**: every check fails until it recovers. There are no reruns.

How a night runs (PS §6): every night has a new `session_id`, and nights are fully isolated. Events are `seq = 1..N`, where seq 1 is
SESSION_START (sent alone and ACKed before anything else) and seq N is SESSION_END. Several nights run at once. Events
may arrive out of order, more than once (same seq and same payload: answer exactly as the first time, even if the rules
have changed since), late or never. If an attack goes through, the attacker may come back later the same night (PS §6.1).

## 2. Request schema (PS §7)

Envelope (every event): `session_id` string, `seq` integer, `type` string, `ts` timestamp (strictly increasing with seq),
`received_at` timestamp (never earlier than ts, unordered, **used by nothing**). Timestamps are exactly `YYYY-MM-DDTHH:MM:SS+06:00`.
Unknown extra fields may appear: ignore them.

| type | Fields besides the envelope | Kind |
|---|---|---|
| SESSION_START | config | control |
| RULES_UPDATE | rules (a complete new ruleset) | control |
| SESSION_END | none | control |
| TRANSFER | customer, account_id, amount, rail, device_id, geo, counterparty, memo (optional) | money-out |
| MFS_CASHOUT | customer, account_id, amount, agent_id, geo, memo (optional) | money-out |
| CARD_TXN | customer, account_id, amount, card_id, merchant, entry_mode | money-out |
| BILL_PAY | customer, account_id, amount, biller_category | money-out |
| SALARY_CREDIT | customer, account_id, amount, source | money-in |
| REMITTANCE_IN | customer, account_id, amount, source_country | money-in |
| LOGIN | customer, device_id, geo, success | other |
| DEVICE_CHANGE | customer, old_device_id, new_device_id | other |
| PASSWORD_RESET | customer, device_id, method | other |
| SIM_SWAP | customer | other |
| BENEFICIARY_ADD | customer, beneficiary | other |
| ANALYST_VERDICT | ref_seq, verdict | other |

Every listed field is required except `memo` (absent or null is OK).

Field types (PS §7.4–7.7):
- `account_id` string `A-...`, one of config.accounts, owned by the event's customer
- `amount` positive integer
- `rail` ∈ {NPSB, BEFTN, RTGS, INTERNAL}. On INTERNAL, `counterparty.account_id` is another A- account of the night.
- `device_id`, `geo`, `memo`, `agent_id`, `card_id`, `biller_category`, `source`, `source_country`, `old_device_id`,
  `new_device_id`, `method` (open string, e.g. SMS_OTP, CALL_CENTER): strings
- `entry_mode` ∈ {ONLINE, POS}; `success` boolean; `ref_seq` integer; `verdict` ∈ {FRAUD, LEGIT}
- **customer**: `id` (C-...), `segment` ∈ {STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL},
  `age_band` ∈ {18-25, 26-35, 36-45, 46-59, 60+}, `account_age_days` int, `last_active_days` int,
  `avg_monthly_out` int (can be 0), `home_geo` string. The profile never changes within a night. Each customer has exactly one account.
- **counterparty**: `account_id` (A-... or X-...), `bank`, `name` strings, `first_seen` date `YYYY-MM-DD` **or null** (the key is required)
- **beneficiary**: `account_id`, `bank`, `name` strings. **merchant**: `id`, `category`, `country` strings.
- **config**: `night_start`, `night_end` timestamps, `hold_capacity_per_hour` int, `gap_timeout_ms` int (1500),
  `accounts` [{account_id, customer_id, balance}], `rules` ruleset. Rulesets are always well-formed (RL §1.1), so we never validate them.

## 3. Response schema (PS §8)

```json
{"decision": "APPROVE|HOLD|DECLINE|ACK", "reason_codes": [...], "matched_rules": [...],
 "actions": [] | [{"type":"FREEZE","account_id":"A-..."}],
 "balance_after": 123,   // money events only (omit/null otherwise)
 "facts": {...},         // events that reached the rule engine
 "explanation": "..."}   // money events, required, not graded
```
- `decision`: APPROVE/HOLD/DECLINE for money-out, APPROVE for money-in, ACK for everything else.
- `reason_codes`: from the matched rules, or one system code from the pipeline. Order matters. `["NONE"]` when there is nothing to report.
- `matched_rules`: ids in evaluation order, `[]` if none matched or the rules weren't evaluated.
- `facts`: value of every feature and built-in fact that an **enabled** rule of the live ruleset reads, with `null` if missing.
  Don't echo `event.*`, disabled rules' facts, or unread features. Names outside the keyword table aren't graded (null or omit them).
- Non-money events: exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- Reason codes: fraud families ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING, DORMANT_REACTIVATION, NONE;
  system codes (pipeline only) ACCOUNT_FROZEN, INSUFFICIENT_FUNDS, HOLD_CAPACITY_EXCEEDED.

### Errors (PS §8.4). Body `{"error":"<CODE>"}`; status and code are both graded

| Status | Code | When |
|---|---|---|
| 400 | MALFORMED_JSON | Body is not valid JSON, or not a JSON object |
| 400 | MISSING_FIELD | Required field absent or null (except `counterparty.first_seen`, `memo`) |
| 400 | INVALID_FIELD | Wrong type / impossible value: non-integer or non-positive amount, unknown rail, malformed timestamp, … |
| 400 | UNKNOWN_TYPE | `type` not an event type |
| 400 | UNKNOWN_SESSION | session_id never had a SESSION_START |
| 400 | UNKNOWN_ACCOUNT | Money event's account_id, or an INTERNAL transfer's counterparty.account_id, not in config.accounts |
| 409 | PAYLOAD_MISMATCH | A seq we already have arrives with a different payload |
| 409 | STALE_SEQ | Event arrives after the night already moved past its seq without it |
| 422 | COMPILATION_FAILED | Could not compile a valid SESSION_START/RULES_UPDATE (never the expected answer) |

Each invalid test event has exactly one problem. A **400 changes no state, is not stored, and does not take its seq's
turn** (a valid event with that seq may come later, or never). **A 422 does take its turn** (RL §1.8).

## 4. Decision pipeline (PS §10.2)

For every valid, new money event, the first step that produces a response ends the pipeline, except that steps 5–7 always follow step 4:

1. **Money in** (SALARY_CREDIT, REMITTANCE_IN): credit; APPROVE `["NONE"]`. No rules.
2. **Frozen account**: DECLINE `["ACCOUNT_FROZEN"]`.
3. **Funds**: available < amount gives DECLINE `["INSUFFICIENT_FUNDS"]`.
4. **Rule engine**: evaluate the live ruleset (RL §1).
5. **Hold capacity**: decision HOLD and this hour's capacity is used up gives decision APPROVE, reason_codes `["HOLD_CAPACITY_EXCEEDED"]`,
   matched_rules unchanged.
6. **Freeze**: final DECLINE and any matched DECLINE rule has freeze gives `actions=[{"type":"FREEZE","account_id":...}]`, account frozen.
   Otherwise `actions=[]`.
7. **Apply and store**: apply the money effect, set balance_after, store the response under its seq.

Steps 2 and 3 have `matched_rules: []`, `actions: []` and are stored. Non-money events skip all steps.

## 5. Ledger, holds, verdicts, freeze (PS §10.1, §10.3–10.5)

- Each A- account opens at its config balance. **Available** = opening − approved debits − open holds + credits.
- Money-out APPROVE debits; HOLD reserves (lowers available); DECLINE changes nothing.
- Money in is always credited, **even into a frozen account**.
- INTERNAL transfer: APPROVE credits the receiver immediately; a HOLD credits it only on a later LEGIT.
- **Capacity**: at most `hold_capacity_per_hour` final HOLDs per Dhaka-clock hour **of the held events' ts**. A step-5 conversion doesn't
  count. Capacity never comes back within the hour, even when a hold is resolved.
- **ANALYST_VERDICT** (ref_seq, verdict): if our stored decision for ref_seq was HOLD and the hold is still open: FRAUD releases it
  (amount back to available), LEGIT captures it (final debit; INTERNAL also credits the receiver). In every other case
  (not a HOLD, already resolved, never processed, given up, future seq, not a money event) there is no money effect.
  **A FRAUD verdict on a TRANSFER** marks `counterparty.account_id` as a confirmed fraudster, whatever we decided. A repeated verdict changes nothing more.
  The response is a plain ACK.
- **FREEZE**: every later money-out from the account is DECLINEd at step 2, for the rest of the night. Money in is unaffected.

## 6. Rule language (RL §1)

Ruleset received: `{version, default:{decision, reason}, rules:[{id, priority, enabled, text}]}`. Compiled rule:
`{id, when: condition, then:{decision, reason, freeze}, stop}`.

```
condition := {"fact": keyword, "op": op, "value": v} | {"all":[c...]} | {"any":[c...]} | {"not": c}
```
- Evaluation order: priority ascending, ties by id in ascending **codepoint** order. `enabled:false` skips the rule completely.
- `stop`: if the rule matches, no later rule is evaluated. A non-matching stop rule has no effect. No rule matches → `default`.
- `freeze` only on DECLINE rules; if it isn't said, it's false.
- Ruleset in force = SESSION_START's, or the latest RULES_UPDATE before the event (seq order). At most 5 levels of nesting.
- `all []` = true; `any []` = false. Every condition is true or false. Nothing ever raises.

| Op | Value | True when |
|---|---|---|
| eq, neq | same JSON type as the fact | equal / not equal; strings exact (case-sensitive, no trim) |
| gt, gte, lt, lte | integer | numeric compare; the fact must be a number (not a bool) |
| in, not_in | array | fact equals one / none of the elements; different types never equal; `in []` false, `not_in []` true |
| contains_any | array of strings | after NFC + lower-case on both sides, the fact contains an element as a substring; `[]` false; `""` matches any present string; non-string fact gives false |
| is_missing | ignored | fact missing or null |

**Missing/mismatch**: for every op except is_missing, the leaf is false if the fact is missing, null or the wrong type, **including neq and
not_in**. A surrounding `not` turns it true. Undefined keywords are missing. Facts that don't apply to the event are missing. Booleans are not numbers.
Numbers are whole and may exceed 32 bits.

### Facts (RL §1.5)
1. `event.<dotted.path>`: any field of the current event. Absent or null is missing; `""` is present. Arrays can't be indexed.
2. Built-ins:

| Keyword | Type | Value |
|---|---|---|
| account.balance | int | available balance of account_id just **before** this event. Money-out only |
| txn.hour | int | Dhaka hour of ts, 0–23. Money-out only |
| txn.geo_is_home | bool | `geo == customer.home_geo` exactly. Money-out events that carry geo (TRANSFER, MFS_CASHOUT); missing on others |
| txn.amount_pct_of_monthly_avg | int | `floor(amount*100 / max(1, avg_monthly_out))`. Money-out only |
| counterparty.is_new | bool | first_seen is null. TRANSFER only |
| counterparty.first_seen_days | int | Dhaka calendar days from first_seen to the event's date. Missing if first_seen is null. TRANSFER only |
| counterparty.confirmed_fraud | bool | payee has had a FRAUD verdict on an earlier transfer to it. TRANSFER only |
| counterparty.mins_since_beneficiary_add | int | floor minutes since this customer last did BENEFICIARY_ADD with beneficiary.account_id == counterparty.account_id. Missing if never. TRANSFER only |

3. Features `f.<name>`: see the table below.

### How features are computed (RL §1.6)
1. History = every valid, non-duplicate event already processed this night, in seq order, whatever its decision (incl. events from
   before the RULES_UPDATE that introduced the rule). Lost, invalid and duplicate events aren't in it.
2. A past event counts only if its value at the feature's **key** equals the current event's. If the current event has no value there,
   the feature is **missing**. A past event without a value there never counts.
3. Window W: the event's ts is in `[t − W, t]` (both ends included). "Minutes since" = whole minutes, rounded down.
4. Features are computed only for events that reach step 4. Undefined features/windows are missing. Never compute them yourself.

### Features (RL §2). OUT4 = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY

**Counts** (empty → 0):

| Keyword | Types | Key | Window | Filter | Current counts |
|---|---|---|---|---|---|
| f.bills_20m | BILL_PAY | account_id | 20 | | no |
| f.card_30m | CARD_TXN | card_id | 30 | | no |
| f.card_cnt_5m | CARD_TXN | card_id | 5 | | no |
| f.card_count_10m | CARD_TXN | card_id | 10 | | no |
| f.card_txn_15m | CARD_TXN | card_id | 15 | | no |
| f.small_card_10m | CARD_TXN | card_id | 10 | amount ≤ 100 | no |
| f.cash_count_60m | MFS_CASHOUT | **customer.id** | 60 | | no |
| f.cashouts_10m | MFS_CASHOUT | account_id | 10 | | no |
| f.dev_big_60m | TRANSFER, MFS_CASHOUT | device_id | 60 | amount ≥ 10000 | no |
| f.dev_fail_30m | LOGIN | device_id | 30 | success == false | no |
| f.failed_25m | LOGIN | customer.id | 25 | success == false | no |
| f.failed_logins_{N}m, N ∈ {20,30,45,60} | LOGIN | customer.id | N | success == false | no |
| f.out_cnt_60m | OUT4 | account_id | 60 | | no |
| f.out_count_{N}m, N ∈ {10,15,20,25,30} | OUT4 | account_id | N | | no |

**Distinct counts** (values of different types differ; empty → 0):

| Keyword | Types | Key | Window | Distinct of | Current counts |
|---|---|---|---|---|---|
| f.agents_90m | MFS_CASHOUT | account_id | 90 | agent_id | **yes** |
| f.cp_senders_30m | TRANSFER | counterparty.account_id | 30 | account_id | **yes** |
| f.senders_15m | TRANSFER | counterparty.account_id | 15 | account_id | **yes** |
| f.senders_to_cp_60m | TRANSFER | counterparty.account_id | 60 | account_id | **yes** |
| f.payers_60m | TRANSFER | counterparty.account_id | 60 | account_id | no |
| f.dev_people_60m | LOGIN, TRANSFER | device_id | 60 | customer.id | no |
| f.devices_60m | LOGIN | customer.id | 60 | device_id | no |

**Sums of amount** (events without amount skipped; empty → 0):

| Keyword | Types | Key | Window | Filter | Current counts |
|---|---|---|---|---|---|
| f.cust_amt_60m | TRANSFER, LOGIN | customer.id | 60 | | no |
| f.out_new_sum_90m | TRANSFER | account_id | 90 | counterparty.first_seen missing or null | no |
| f.out_sum_30m_inc | OUT4 | account_id | 30 | | **yes** |
| f.out_sum_{N}m, N ∈ {15,30,60,90} | OUT4 | account_id | N | | no |

**Max of amount** (empty → **missing**):

| Keyword | Types | Key | Window | Current counts |
|---|---|---|---|---|
| f.card_max_120m | CARD_TXN | card_id | 120 | **yes** |
| f.card_max_30m | CARD_TXN | card_id | 30 | no |
| f.cash_max_45m | MFS_CASHOUT | account_id | 45 | no |
| f.tr_max_60m | TRANSFER | account_id | 60 | no |

**Minutes since the latest earlier qualifying event** (whole minutes, floor; none → **missing**):

| Keyword | Types | Key | Filter |
|---|---|---|---|
| f.mins_since_device_change | DEVICE_CHANGE | customer.id | |
| f.mins_since_fail | LOGIN | customer.id | success == false |
| f.mins_since_login | LOGIN | customer.id | success == true |
| f.mins_since_out | OUT4 | account_id | |
| f.mins_since_reset | PASSWORD_RESET | customer.id | |
| f.mins_since_sim_swap | SIM_SWAP | customer.id | |

**Last value of the latest earlier qualifying event** (none, **or that latest event lacks the field** → missing):

| Keyword | Types | Key | Field |
|---|---|---|---|
| f.last_memo | TRANSFER | account_id | memo |
| f.last_out_memo | TRANSFER, MFS_CASHOUT | account_id | memo |
| f.last_reset_method | PASSWORD_RESET | customer.id | method |
| f.new_device | DEVICE_CHANGE | customer.id | new_device_id |

Notes: there is no window on the last-value and mins-since features (they cover the whole night so far). MFS_CASHOUT has no `device_id`,
so it never counts for device-keyed features. LOGIN has no amount, so it adds nothing to `f.cust_amt_60m`.

### How the desk speaks (RL §1.7)
- No code names. Each phrase fits exactly one keyword. "Outgoing payments" are always said with their four kinds.
- Numbers are in digits exactly (50000, 60, -5), never "50k" or "an hour". Open text values are in double quotes, exact (case, spacing, Bangla).
- Enum values may be said in plain words that fit exactly one value ("sent by RTGS", "elderly customers", "aged 60 or more" = "60+").
- Booleans true/false, null is null. A type that differs from the fact's type is named: "the number 1", "the string \"7000\"".
- gte: "X or more", "at least X". lte: "X or less", "no more than X". gt: "more than X". lt: "less than X". No vague words.
- neq: "is not equal to", "is something other than". not: "it is not the case that ...", said once over its group.
  is_missing: "is missing or null". "Unless" is never used.
- in/not_in: "is one of" / "is none of" (also for one element). contains_any: "contains any of these, ignoring case: ...".
  Empty: "one of an empty list of values, which is never true"; "all of an empty list of conditions are met, which is always true".
- Grouping: "both ... and ...", "either ... or ...", "all of these: ...", "any one of these: ...", "three things: ...". Never a bare "A and B or C".
- Every part of the condition is said, and nothing else.

### Outcome words (RL §1.7, §2). Always said completely, once

| Part | Words |
|---|---|
| APPROVE / HOLD / DECLINE | "approve it" / "hold it (for the analysts)" / "decline it" |
| ACCOUNT_TAKEOVER | "as an account takeover" |
| MULE_ACTIVITY | "as mule activity" |
| SOCIAL_ENGINEERING_SCAM | "as a social engineering scam" |
| CARD_TESTING | "as card testing" |
| DORMANT_REACTIVATION | "as a dormant reactivation" |
| NONE | "with no fraud reason" |
| freeze true | "freeze the account" (otherwise not said) |
| stop true / false | "don't check any further rules" / "keep checking the rest" (always said) |

"stop", "block", "reject", "flag" and "allow" are never used for an outcome.

### Compile failure (RL §1.8)
Success gives the plain ACK. Failure gives 422 COMPILATION_FAILED, which takes its seq's turn (a duplicate gets 422 again). A failed SESSION_START still creates
the night (config and accounts) with **no rules**, so every rule-engine event gets the ruleset's `default`. A failed RULES_UPDATE keeps the
previous ruleset. Compiling counts toward the 8 s limit.

## 7. Scoring (PS §11)

Each graded field is one check: status/error code, decision, reason_codes, matched_rules, actions, balance_after, and every facts value.

| Dimension | Marks |
|---|---|
| Facts & features | 18 |
| Rule engine | 14 |
| Concurrency | 12 |
| Out-of-order handling | 12 |
| Consequences (Taka) | 12 |
| Ledger | 10 |
| Idempotency | 9 |
| Validation | 7 |
| Isolation | 6 |
| **Total** | **100** |

Graded against our own night: after a wrong answer, later answers are compared with what a correct service would say given our
earlier answers. Taka saved = fraud Taka held/declined − 1.5 × legit Taka held/declined, normalized against the correct service and clamped to 0..1.
Ranking: total score, then Taka saved, then the video.

## 8. Timing and reliability (PS §6.2, §12)

| Item | Value |
|---|---|
| Health readiness | up to 90 s before the first night |
| Per /decide | 8 s, **including events we hold back** and compilation |
| Gap timeout | `config.gap_timeout_ms` = 1500 ms |
| Out-of-order wave stagger | ≤ 100 ms |
| Late copy of a dropped event | ≥ 4 s after its slot was given up (gets STALE_SEQ) |
| Rush hour | ~30 concurrent requests; several nights at once |
| Uptime | the whole evaluation window, until **12 Dec 2026, 10:00 PM** (rulebook: unchanged until 14 Dec 10:00 PM) |

## 9. Submission (PS §13, Rulebook §3.1, §4.1)

Before **10:00 PM, 10 Dec**, via the form:
1. Public **HTTPS** base URL (no localhost, no expiring tunnels) with `GET /health` returning 200.
2. GitHub repo link (public or shared with the organizers **after** the deadline) and the **commit hash of the deployed version**.
3. Explanation video (tie-break only).
4. README: setup, tech stack, **AI tools used**, credits for every library/API/model.
No commits or redeploys after 10:00 PM. Don't share the solution with other teams during the round.

## 10. Open questions (assumptions until the organizers confirm)

1. **Several matched non-stop rules with different decisions/reasons.** The spec only says reason_codes come "from the matched rules"
   in order and matched_rules are in evaluation order. **Assumption:** the most severe decision wins (DECLINE > HOLD > APPROVE);
   reason_codes = reasons of all matched rules, deduplicated, in evaluation order, with NONE dropped unless the list would be empty
   (then `["NONE"]`). No match gives `[default.reason]`. *To confirm with the organizers.*
2. Order of 400 checks when an event could fail two ways. The spec says each invalid test event has exactly one problem, so we use:
   envelope → UNKNOWN_TYPE → type fields → UNKNOWN_SESSION → UNKNOWN_ACCOUNT → (sequencer) PAYLOAD_MISMATCH / STALE_SEQ.
3. Duplicate of a seq whose first copy got 400: it isn't stored, so it's processed as a new event (follows from PS §8.4).
4. Gap timer start: when an event with seq > next_seq is waiting and next_seq hasn't arrived. When it fires, every missing seq
   below the lowest buffered seq is given up at once (consecutive drops cost one timeout, keeping waits under the 8 s limit).
5. Negative `account_age_days` / `last_active_days` / `avg_monthly_out`, and `seq` ≤ 0: we treat them as INVALID_FIELD (an "impossible value").
6. Is `default.reason` NONE reported as `["NONE"]` when the default is used? Yes, it is the reason of the default.
