"""Fact lookup: event.* fields, built-in facts, and f.* features (RL §1.5). Owner: Person B."""
from __future__ import annotations

from typing import Any

from app.types import MISSING, Event, Session

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def builtin(name: str, event: Event, session: Session) -> Any:
    """Built-in fact value or MISSING (RL §1.5.2). account.balance is the available balance
    just before this event; txn.* are money-out only; counterparty.* are TRANSFER only."""
    raise NotImplementedError


def resolve(name: str, event: Event, session: Session) -> Any:
    """Any fact by keyword: event.<path> -> event.get, BUILTINS -> builtin, f.* -> features.compute.
    Anything else is MISSING (RL §1.5)."""
    raise NotImplementedError
