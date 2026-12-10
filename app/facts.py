"""Fact lookup: event fields, built-ins, and history features."""
from __future__ import annotations

from datetime import date
from app.features import FEATURES, compute
from app.types import Event, MISSING, MONEY_OUT, Session

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def builtin(name: str, event: Event, session: Session):
    if name == "account.balance":
        account_id = event.get("account_id")
        if event.type not in MONEY_OUT or account_id is MISSING or session.ledger is None:
            return MISSING
        return session.ledger.available(account_id)
    if name == "txn.hour":
        return event.ts.hour if event.type in MONEY_OUT else MISSING
    if name == "txn.geo_is_home":
        if event.type not in {"TRANSFER", "MFS_CASHOUT"}:
            return MISSING
        geo, home = event.get("geo"), event.get("customer.home_geo")
        return MISSING if geo is MISSING or home is MISSING else geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        amount, average = event.get("amount"), event.get("customer.avg_monthly_out")
        if event.type not in MONEY_OUT or type(amount) is not int or type(average) is not int:
            return MISSING
        return amount * 100 // max(1, average)

    if event.type != "TRANSFER":
        return MISSING
    counterparty = event.payload.get("counterparty")
    first_seen = (counterparty.get("first_seen") if isinstance(counterparty, dict)
                  and "first_seen" in counterparty else MISSING)
    payee = event.get("counterparty.account_id")
    if name == "counterparty.is_new":
        return True if first_seen is None else MISSING if first_seen is MISSING else False
    if name == "counterparty.first_seen_days":
        if first_seen is MISSING or first_seen is None or type(first_seen) is not str:
            return MISSING
        try:
            return (event.ts.date() - date.fromisoformat(first_seen)).days
        except ValueError:
            return MISSING
    if name == "counterparty.confirmed_fraud":
        if payee is MISSING or session.ledger is None:
            return MISSING
        return payee in session.ledger.fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        customer_id = event.get("customer.id")
        if customer_id is MISSING or payee is MISSING:
            return MISSING
        matching = [past for past in session.history
                    if past.type == "BENEFICIARY_ADD"
                    and past.get("customer.id") == customer_id
                    and past.get("beneficiary.account_id") == payee]
        if not matching:
            return MISSING
        latest = max(matching, key=lambda past: past.ts)
        return int((event.ts - latest.ts).total_seconds() // 60)
    return MISSING


def resolve(name: str, event: Event, session: Session):
    if name.startswith("event."):
        return event.get(name[6:])
    if name in BUILTINS:
        return builtin(name, event, session)
    if name in FEATURES:
        return compute(name, event, session.history)
    return MISSING
