"""Tests for ledger. Owner: Person D."""
from datetime import datetime

from app.ledger import Hold, Ledger

CFG = {"accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000},
                    {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]}


def led() -> Ledger:
    l = Ledger()
    l.open(CFG)
    return l


def test_open_credit_debit():
    l = led()
    assert l.available("A-1") == 1000
    l.debit("A-1", 300)
    l.credit("A-1", 50)
    assert l.available("A-1") == 750


def test_reserve_then_fraud_releases():
    l = led()
    l.reserve(Hold(5, "A-1", 400))
    assert l.available("A-1") == 600
    l.apply_verdict(5, "FRAUD", {"type": "BILL_PAY"})
    assert l.available("A-1") == 1000
    l.apply_verdict(5, "FRAUD", {"type": "BILL_PAY"})   # repeat: nothing more
    assert l.available("A-1") == 1000


def test_reserve_then_legit_captures_and_credits_internal():
    l = led()
    l.reserve(Hold(5, "A-1", 400, internal_to="A-2"))
    l.apply_verdict(5, "LEGIT", {"type": "TRANSFER", "counterparty": {"account_id": "A-2"}})
    assert l.available("A-1") == 600
    assert l.available("A-2") == 400
    l.apply_verdict(5, "LEGIT", None)                  # already resolved
    assert l.available("A-2") == 400


def test_fraud_on_transfer_marks_payee_without_hold():
    l = led()
    l.apply_verdict(3, "FRAUD", {"type": "TRANSFER", "counterparty": {"account_id": "X-9"}})
    assert "X-9" in l.fraud_payees
    assert l.available("A-1") == 1000


def test_legit_or_non_transfer_does_not_mark_payee():
    l = led()
    l.apply_verdict(3, "LEGIT", {"type": "TRANSFER", "counterparty": {"account_id": "X-9"}})
    l.apply_verdict(4, "FRAUD", {"type": "MFS_CASHOUT"})
    l.apply_verdict(7, "FRAUD", None)                  # never processed
    assert l.fraud_payees == set()


def test_capacity_per_dhaka_hour():
    l = led()
    t1 = datetime.fromisoformat("2026-12-10T23:05:00+06:00")
    t2 = datetime.fromisoformat("2026-12-10T23:59:59+06:00")
    t3 = datetime.fromisoformat("2026-12-11T00:00:00+06:00")
    assert Ledger.hour_key(t1) == "2026-12-10T23"
    l.use_capacity(t1)
    assert l.capacity_left(t2, 2)
    l.use_capacity(t2)
    assert not l.capacity_left(t2, 2)
    assert l.capacity_left(t3, 2)


def test_freeze_is_permanent_and_money_in_still_credits():
    l = led()
    l.freeze("A-1")
    l.credit("A-1", 10)
    assert "A-1" in l.frozen and l.available("A-1") == 1010
