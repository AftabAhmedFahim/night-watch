"""The compiler prompt (RL §1.7 conventions, §2 keyword table, Night 0 example as few-shot).
Owner: Person A.

The LLM only writes conditions (`when`). Outcome words are regex-parsed in compiler.py, never asked for here.
"""
from __future__ import annotations

import json

# --- vocabulary (RL §1.5, §2) ------------------------------------------------------------------

BUILTIN_FACTS = {
    "account.balance": "int",
    "txn.hour": "int",
    "txn.geo_is_home": "bool",
    "txn.amount_pct_of_monthly_avg": "int",
    "counterparty.is_new": "bool",
    "counterparty.first_seen_days": "int",
    "counterparty.confirmed_fraud": "bool",
    "counterparty.mins_since_beneficiary_add": "int",
}

FEATURES = (
    {"f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m", "f.card_txn_15m", "f.small_card_10m",
     "f.cash_count_60m", "f.cashouts_10m", "f.dev_big_60m", "f.dev_fail_30m", "f.failed_25m", "f.out_cnt_60m",
     "f.agents_90m", "f.cp_senders_30m", "f.senders_15m", "f.senders_to_cp_60m", "f.payers_60m",
     "f.dev_people_60m", "f.devices_60m", "f.cust_amt_60m", "f.out_new_sum_90m", "f.out_sum_30m_inc",
     "f.card_max_120m", "f.card_max_30m", "f.cash_max_45m", "f.tr_max_60m",
     "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
     "f.mins_since_reset", "f.mins_since_sim_swap",
     "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.new_device"}
    | {f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)}
    | {f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)}
    | {f"f.out_sum_{n}m" for n in (15, 30, 60, 90)}
)

VALID_KEYWORDS = frozenset(BUILTIN_FACTS) | frozenset(FEATURES)

# event.<path> fields of RL §2 (plus the envelope, which is also a field of every event).
VALID_EVENT_PATHS = frozenset({
    "session_id", "seq", "type", "ts", "received_at",
    "amount", "account_id", "customer.id", "customer.segment", "customer.age_band",
    "customer.account_age_days", "customer.last_active_days", "customer.avg_monthly_out", "customer.home_geo",
    "geo", "device_id", "rail", "memo",
    "counterparty.account_id", "counterparty.bank", "counterparty.name", "counterparty.first_seen",
    "agent_id", "card_id", "merchant.id", "merchant.category", "merchant.country", "entry_mode",
    "biller_category", "source", "source_country", "success", "old_device_id", "new_device_id", "method",
    "beneficiary.account_id", "beneficiary.bank", "beneficiary.name", "ref_seq", "verdict",
})

# Published enums (PS §7). A string value outside these is only valid if the text quotes it.
ENUMS = {
    "event.type": frozenset({"SESSION_START", "RULES_UPDATE", "SESSION_END", "TRANSFER", "MFS_CASHOUT", "CARD_TXN",
                             "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN", "LOGIN", "DEVICE_CHANGE",
                             "PASSWORD_RESET", "SIM_SWAP", "BENEFICIARY_ADD", "ANALYST_VERDICT"}),
    "event.customer.segment": frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}),
    "event.customer.age_band": frozenset({"18-25", "26-35", "36-45", "46-59", "60+"}),
    "event.rail": frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"}),
    "event.entry_mode": frozenset({"ONLINE", "POS"}),
    "event.verdict": frozenset({"FRAUD", "LEGIT"}),
}

BOOL_FACTS = frozenset({"txn.geo_is_home", "counterparty.is_new", "counterparty.confirmed_fraud", "event.success"})

# Features whose definition contains a fixed number that a text says but that is not a value.
FIXED_NUMBERS = {"f.dev_big_60m": (10000,), "f.small_card_10m": (100,)}


# --- prompt -----------------------------------------------------------------------------------

SYSTEM_PROMPT = r"""You translate a bank fraud desk's English rules into condition JSON. Exact, literal translation only.

## Condition language
condition := {"fact": KEYWORD, "op": OP, "value": V} | {"all": [condition, ...]} | {"any": [condition, ...]} | {"not": condition}
OP: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing.
- eq/neq: value of the same JSON type as the fact, unless the text names another type (see Types).
- gt/gte/lt/lte: integer value.  in/not_in: array.  contains_any: array of strings.  is_missing: value null.

## Phrase -> operator (the desk never deviates)
- "X or more", "at least X" -> gte X.   "X or less", "no more than X" -> lte X.
- "more than X" -> gt X.   "less than X" -> lt X.   "is"/"equals" -> eq.
- "is not equal to", "is something other than" -> neq.   NEVER turn these into not+eq.
- "it is not the case that ..." -> {"not": ...} wrapping exactly the group it is said over. Only this phrase makes "not".
- "is missing or null" -> {"op": "is_missing", "value": null}.
- "is one of ..." -> in [...];  "is none of ..." -> not_in [...] (even for a list of one element). Keep every element, in order.
- "contains any of these, ignoring case: ..." -> contains_any [...] with the strings exactly as written (do not lower-case them).
- "one of an empty list of values, which is never true" -> in [];  "none of an empty list ..." -> not_in [].
- "all of an empty list of conditions are met, which is always true" -> {"all": []};
  "any of an empty list of conditions ..., which is never true" -> {"any": []}.
- Grouping: "both A and B" / "all of these" / "three things: A, B, C" -> all.  "either A or B" / "any one of these" -> any.
  Follow the grouping words exactly; nest as said.

## Values and types
- Numbers: digits exactly as written ("50000", "-5"); JSON integers.
- Text in double quotes is an open text value: copy it exactly (case, spaces, Bangla) as a JSON string.
- Enum values said in plain words map to the one published value:
  segment STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL ("elderly customers" -> event.customer.segment eq "ELDERLY");
  age band "18-25"|"26-35"|"36-45"|"46-59"|"60+" ("aged 60 or more" -> event.customer.age_band eq "60+", a string, NOT gte);
  rail NPSB|BEFTN|RTGS|INTERNAL ("sent by RTGS" -> event.rail eq "RTGS"); entry mode ONLINE|POS; verdict FRAUD|LEGIT;
  event type TRANSFER|MFS_CASHOUT|CARD_TXN|BILL_PAY|SALARY_CREDIT|REMITTANCE_IN|LOGIN|DEVICE_CHANGE|PASSWORD_RESET|SIM_SWAP|BENEFICIARY_ADD|ANALYST_VERDICT.
- Booleans true/false, null is null.
- Types: when the text names a type that differs from the fact ("the number 1", "the string \"7000\""), use exactly that type:
  "whether the payee is new equals the number 1" -> {"fact":"counterparty.is_new","op":"eq","value":1} (integer 1, NOT true).
  "the amount equals the string \"7000\"" -> {"fact":"event.amount","op":"eq","value":"7000"}.
- Never add a condition that is not said (no event.type check unless the text states the type as its own condition).
  "it's a transfer to a payee they have never paid before" is ONE fact: counterparty.is_new eq true.

## Facts
1) Event fields: "event." + dotted path of the current event. Paths: type, amount, account_id, customer.id, customer.segment,
customer.age_band, customer.account_age_days (days since account opened), customer.last_active_days (days since last active
before tonight), customer.avg_monthly_out, customer.home_geo (usual city), geo (where this event was made), device_id, rail, memo,
counterparty.account_id, counterparty.bank, counterparty.name, counterparty.first_seen, agent_id, card_id, merchant.id,
merchant.category, merchant.country, entry_mode, biller_category, source (who paid the salary), source_country, success (login worked),
old_device_id, new_device_id, method (password reset method), beneficiary.account_id, beneficiary.bank, beneficiary.name, ref_seq, verdict.

2) Built-in facts:
- account.balance (int): what the customer could still spend from the account just before this event.
- txn.hour (int 0-23): hour on a Dhaka clock when the event happened.
- txn.geo_is_home (bool): whether the event's place (geo) is exactly the customer's home place.
- txn.amount_pct_of_monthly_avg (int): the amount as a whole percentage of the customer's average monthly outgoing amount.
- counterparty.is_new (bool): a transfer to a payee this customer has never paid before.
- counterparty.first_seen_days (int): how many days ago (Dhaka calendar) the customer first paid this payee.
- counterparty.confirmed_fraud (bool): the analysts have confirmed this payee as a fraudster.
- counterparty.mins_since_beneficiary_add (int): full minutes since this customer last added this payee as a beneficiary.

3) Features. "Outgoing payments" = transfers, MFS cash-outs, card payments and bill payments (the desk always lists all four).
"earlier/before this one" = the current event does NOT count. "including this one / this one also counts" = current counts.
Choose the row whose WINDOW, KEY, FILTER and CURRENT-COUNTS all match the text. The window must match exactly.
Counts:
- f.bills_20m: earlier bill payments, same account, 20 min.
- f.card_30m: earlier card payments, same card, 30 min.
- f.card_cnt_5m: earlier card payments, same card, 5 min.
- f.card_count_10m: earlier card payments, same card, 10 min.
- f.card_txn_15m: earlier card payments, same card, 15 min.
- f.small_card_10m: earlier card payments of 100 or less, same card, 10 min.
- f.cash_count_60m: earlier MFS cash-outs of the same CUSTOMER, 60 min.
- f.cashouts_10m: earlier MFS cash-outs of the same ACCOUNT, 10 min.
- f.dev_big_60m: earlier transfers or MFS cash-outs of 10000 or more from the same device, 60 min.
- f.dev_fail_30m: earlier failed logins on the same DEVICE, 30 min.
- f.failed_25m: earlier failed logins of the same customer, 25 min.
- f.failed_logins_20m / f.failed_logins_30m / f.failed_logins_45m / f.failed_logins_60m: earlier failed logins of the same customer, 20/30/45/60 min.
- f.out_cnt_60m: earlier outgoing payments, same account, 60 min.
- f.out_count_10m / f.out_count_15m / f.out_count_20m / f.out_count_25m / f.out_count_30m: earlier outgoing payments, same account, 10/15/20/25/30 min.
Distinct counts:
- f.agents_90m: different MFS agents among MFS cash-outs of the same account, 90 min, INCLUDING this one.
- f.cp_senders_30m: different sending accounts among transfers to the same payee account, 30 min, INCLUDING this one.
- f.senders_15m: different sending accounts among transfers to the same payee account, 15 min, INCLUDING this one.
- f.senders_to_cp_60m: different sending accounts among transfers to the same payee account, 60 min, INCLUDING this one.
- f.payers_60m: different sending accounts among EARLIER transfers to the same payee account, 60 min, this one NOT counted.
- f.dev_people_60m: different customers among earlier logins or transfers on the same device, 60 min.
- f.devices_60m: different devices among earlier logins of the same customer, 60 min.
Sums of amount:
- f.cust_amt_60m: total amount of earlier transfers or logins of the same customer, 60 min.
- f.out_new_sum_90m: total amount of earlier transfers from the same account to payees never paid before (first-paid date missing or null), 90 min.
- f.out_sum_30m_inc: total amount of outgoing payments of the same account, 30 min, INCLUDING this one.
- f.out_sum_15m / f.out_sum_30m / f.out_sum_60m / f.out_sum_90m: total amount of earlier outgoing payments, same account, 15/30/60/90 min, this one NOT counted.
Largest amount:
- f.card_max_120m: largest card payment amount, same card, 120 min, INCLUDING this one.
- f.card_max_30m: largest earlier card payment amount, same card, 30 min.
- f.cash_max_45m: largest earlier MFS cash-out amount, same account, 45 min.
- f.tr_max_60m: largest earlier transfer amount, same account, 60 min.
Minutes since the latest earlier ... (no window):
- f.mins_since_device_change (device change of the customer), f.mins_since_fail (failed login of the customer),
  f.mins_since_login (successful login of the customer), f.mins_since_out (outgoing payment of the account),
  f.mins_since_reset (password reset of the customer), f.mins_since_sim_swap (SIM swap of the customer).
  "SIM was swapped 60 minutes ago or less" -> f.mins_since_sim_swap lte 60.
Value from the latest earlier ... (no window):
- f.last_memo: memo of the latest earlier transfer of the account.
- f.last_out_memo: memo of the latest earlier transfer or MFS cash-out of the account.
- f.last_reset_method: method of the customer's latest earlier password reset.
- f.new_device: new device id of the customer's latest earlier device change.

## Things the table does not define
If a phrase fits no keyword exactly (a risk score, a window the table lacks such as outgoing payments in 45 minutes or failed
logins in 50 minutes, a field that does not exist), write the fact as "undefined:<short description with the number>",
e.g. "undefined:out_count_45m", "undefined:risk_score". NEVER substitute the nearest real keyword. Keep the op and value as said.

## Outcome
Ignore the outcome part of the text (approve/hold/decline, reason, freeze, stop): it is handled elsewhere. Translate only the condition.

## Output
Reply with ONE JSON object only: {"conditions": [{"i": <rule index>, "when": <condition>}, ...]} with exactly one entry per rule.
"""

EXAMPLES = [
    ("If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on "
     "top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments "
     "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account "
     "takeover, freeze the account, and don't check any further rules.",
     {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
              {"fact": "counterparty.is_new", "op": "eq", "value": True},
              {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                       {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}),
    ("Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM swap "
     "was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount is at "
     "least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill "
     "payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
     {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
              {"fact": "counterparty.is_new", "op": "eq", "value": True},
              {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                       {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}),
    ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 "
     "minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
              {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}),
]


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(", ", ": "))


def build_prompt(texts: list[str], repair_errors: list[str] | None = None) -> str:
    """One prompt for all `texts`; the reply is {"conditions": [{"i": n, "when": ...}]}."""
    parts = [SYSTEM_PROMPT, "## Examples (Night 0)"]
    for text, when in EXAMPLES:
        parts.append(f"Rule: {text}\nwhen: {_dump(when)}")
    parts.append("## Rules to translate")
    for i, text in enumerate(texts):
        parts.append(f"[{i}] {text}")
    if repair_errors:
        parts.append("## Your previous answer for these rules was rejected. Fix exactly these problems:")
        parts.extend(f"- {error}" for error in repair_errors)
    parts.append(f'Return {{"conditions": [...]}} with exactly {len(texts)} entries, i = 0..{len(texts) - 1}. JSON only.')
    return "\n\n".join(parts)
