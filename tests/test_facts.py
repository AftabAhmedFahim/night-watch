from datetime import datetime

from app.facts import builtin
from app.types import Event, Session, MISSING


class LedgerStub:
    fraud_payees = {"X-9"}

    def available(self, account_id):
        return 700


def make_event(kind="TRANSFER", **fields):
    return Event(2, kind, datetime(2026, 12, 10, 23, 20), {"type": kind, **fields})


def test_transfer_builtins_and_missing_first_seen():
    event = make_event(account_id="A-1", amount=15000, geo="Dhaka",
                       customer={"home_geo": "Dhaka", "avg_monthly_out": 30000},
                       counterparty={"account_id": "X-9", "first_seen": None})
    session = Session("S", ledger=LedgerStub())
    assert builtin("account.balance", event, session) == 700
    assert builtin("txn.geo_is_home", event, session) is True
    assert builtin("txn.amount_pct_of_monthly_avg", event, session) == 50
    assert builtin("counterparty.is_new", event, session) is True
    assert builtin("counterparty.confirmed_fraud", event, session) is True
    assert builtin("counterparty.first_seen_days", event, session) is MISSING


def test_beneficiary_minutes_uses_latest_history_event():
    old = Event(1, "BENEFICIARY_ADD", datetime(2026, 12, 10, 23, 0),
                {"customer": {"id": "C-1"}, "beneficiary": {"account_id": "X-9"}})
    event = make_event(customer={"id": "C-1"}, counterparty={"account_id": "X-9", "first_seen": None})
    session = Session("S", history=[old], ledger=LedgerStub())
    assert builtin("counterparty.mins_since_beneficiary_add", event, session) == 20
