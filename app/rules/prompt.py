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

SYSTEM_PROMPT = r"""Translate the CONDITION of each bank fraud rule into JSON (ignore its outcome). Literal: every part said, nothing added.
condition := {"fact":K,"op":OP,"value":V} | {"all":[c,...]} | {"any":[c,...]} | {"not":c}

WORDING -> OP
"X or more","at least X" gte | "X or less","no more than X" lte | "more than X" gt | "less than X" lt | "is","equals" eq
"is not equal to","is something other than" neq (never not+eq) | "it is not the case that ..." {"not":...} over exactly that group
"is missing or null" is_missing, value null | "is one of" in [...] | "is none of" not_in [...] (also for 1 element)
"contains any of these, ignoring case: ..." contains_any [strings exactly as written]
"one of an empty list of values, which is never true" in [] | "all of an empty list of conditions ..., always true" {"all":[]}
"both","all of these","three things" all | "either","any one of these" any | nest exactly as said

VALUES: integers as written; "quoted" text copied exactly (case, spaces, Bangla); true/false; null.
A named type wins: "the number 1" -> 1 (even on a boolean fact); "the string \"7000\"" -> "7000".
Plain-word enums -> the published value: segment STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL ("elderly customers" = segment "ELDERLY");
age_band 18-25|26-35|36-45|46-59|60+ ("aged 60 or more" = age_band eq "60+", not gte); rail NPSB|BEFTN|RTGS|INTERNAL; entry_mode ONLINE|POS;
verdict FRAUD|LEGIT; type TRANSFER|MFS_CASHOUT|CARD_TXN|BILL_PAY|SALARY_CREDIT|REMITTANCE_IN|LOGIN|DEVICE_CHANGE|PASSWORD_RESET|SIM_SWAP|BENEFICIARY_ADD|ANALYST_VERDICT.
No event.type leaf unless the type is said as a condition of its own ("a transfer to a payee never paid before" = counterparty.is_new eq true).

FACTS
event.<path> of the current event: type amount account_id customer.{id,segment,age_band,account_age_days,last_active_days,avg_monthly_out,
home_geo} geo device_id rail memo counterparty.{account_id,bank,name,first_seen} agent_id card_id merchant.{id,category,country}
entry_mode biller_category source source_country success old_device_id new_device_id method beneficiary.{account_id,bank,name} ref_seq verdict
account.balance: spendable before this event | txn.hour: Dhaka hour 0-23 | txn.geo_is_home: bool, geo is the customer's home place
txn.amount_pct_of_monthly_avg: amount as % of avg monthly outgoing | counterparty.is_new: bool, payee never paid before
counterparty.first_seen_days: days since first paid this payee | counterparty.confirmed_fraud: bool, analysts confirmed payee as fraudster
counterparty.mins_since_beneficiary_add: minutes since the customer added this payee as a beneficiary
FEATURES (number in the name = window in minutes; OUT = outgoing payments: transfers, MFS cash-outs, card payments, bill payments;
earlier events only, except +cur = the current event also counts)
count: f.out_count_10m/15m/20m/25m/30m, f.out_cnt_60m: OUT of account | f.failed_logins_20m/30m/45m/60m, f.failed_25m: failed logins of customer
 f.card_cnt_5m, f.card_count_10m, f.card_txn_15m, f.card_30m: card payments of card | f.small_card_10m: card payments of 100 or less, of card
 f.bills_20m: bill payments of account | f.cash_count_60m: MFS cash-outs of CUSTOMER | f.cashouts_10m: MFS cash-outs of ACCOUNT
 f.dev_big_60m: transfers/MFS cash-outs of 10000 or more on device | f.dev_fail_30m: failed logins on DEVICE
distinct: f.senders_15m +cur, f.cp_senders_30m +cur, f.senders_to_cp_60m +cur, f.payers_60m: sending accounts of transfers to the same payee
 f.agents_90m +cur: MFS agents of the account's cash-outs | f.dev_people_60m: customers of logins/transfers on device | f.devices_60m: devices of customer's logins
sum of amount: f.out_sum_15m/30m/60m/90m: OUT of account | f.out_sum_30m_inc +cur: OUT of account
 f.cust_amt_60m: transfers and logins of customer | f.out_new_sum_90m: account's transfers to never-paid payees
largest amount: f.card_max_120m +cur, f.card_max_30m: card payments of card | f.cash_max_45m: account's MFS cash-outs | f.tr_max_60m: account's transfers
minutes since the latest earlier (no window): f.mins_since_device_change, f.mins_since_fail (failed login), f.mins_since_login (successful login),
 f.mins_since_out (OUT of account), f.mins_since_reset (password reset), f.mins_since_sim_swap
value of the latest earlier (no window): f.last_memo (account's transfer), f.last_out_memo (transfer or MFS cash-out), f.last_reset_method,
 f.new_device (new device of the customer's latest device change)

TRAPS: irregular names; the window and +cur decide the name, never the wording:
OUT count 60 = f.out_cnt_60m (not out_count_60m) | failed logins 25 = f.failed_25m (not failed_logins_25m)
card count 5 = f.card_cnt_5m, 10 = f.card_count_10m, 15 = f.card_txn_15m, 30 = f.card_30m
OUT sum 30: current excluded = f.out_sum_30m, current counts = f.out_sum_30m_inc
senders to payee 15 = f.senders_15m, 30 = f.cp_senders_30m, 60 current counts = f.senders_to_cp_60m, 60 current excluded = f.payers_60m
Nothing fits (a risk score, a window not listed like OUT count 45 or failed logins 50) -> fact "undefined:<what>_<N>m". Never the nearest keyword.

REPLY only {"conditions":[{"i":<rule index>,"when":<condition>},...]}, one entry per rule.
"""

EXAMPLE = (
    "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on "
    "top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments "
    "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account "
    "takeover, freeze the account, and don't check any further rules.",
    {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
             {"fact": "counterparty.is_new", "op": "eq", "value": True},
             {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                      {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
)


def build_prompt(texts: list[str], repair_errors: list[str] | None = None) -> str:
    """One prompt for all `texts`; the reply is {"conditions": [{"i": n, "when": ...}]}."""
    example = json.dumps(EXAMPLE[1], separators=(",", ":"))
    parts = [SYSTEM_PROMPT, f"EXAMPLE\nRule: {EXAMPLE[0]}\nwhen: {example}", "RULES"]
    parts += [f"[{i}] {text}" for i, text in enumerate(texts)]
    if repair_errors:
        parts.append("Your previous answer was rejected. Fix exactly these problems:\n" + "\n".join(f"- {e}" for e in repair_errors))
    parts.append(f"Return exactly {len(texts)} entries, i = 0..{len(texts) - 1}. JSON only.")
    return "\n\n".join(parts)
