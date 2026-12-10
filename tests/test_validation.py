"""Tests for validation. Owner: Person C."""

from app.session import SessionStore
from app.validation import validate


TS = "2026-12-10T22:30:00+06:00"


def start_body(**overrides):
    body = {
        "session_id": "S-1", "seq": 1, "type": "SESSION_START", "ts": TS, "received_at": TS,
        "config": {
            "night_start": TS, "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }
    body.update(overrides)
    return body


def transfer(**overrides):
    body = {
        "session_id": "S-1", "seq": 2, "type": "TRANSFER", "ts": TS, "received_at": TS,
        "customer": {"id": "C-1", "segment": "GENERAL", "age_band": "26-35",
                      "account_age_days": 10, "last_active_days": 1, "avg_monthly_out": 0, "home_geo": "Dhaka"},
        "account_id": "A-1", "amount": 10, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
        "memo": None,
    }
    body.update(overrides)
    return body


def session_with_start():
    store = SessionStore()
    session = store.create("S-1")
    session.config = start_body()["config"]
    return store


def test_malformed_and_envelope_errors():
    store = SessionStore()
    assert validate([], store) == (400, "MALFORMED_JSON")
    assert validate({"session_id": "S"}, store) == (400, "MISSING_FIELD")
    assert validate({**start_body(), "seq": True}, store) == (400, "INVALID_FIELD")


def test_unknown_type_and_timestamp_errors():
    store = SessionStore()
    assert validate({**start_body(), "type": "NOPE"}, store) == (400, "UNKNOWN_TYPE")
    assert validate({**start_body(), "ts": "2026-13-10T22:30:00+06:00"}, store) == (400, "INVALID_FIELD")


def test_nested_fields_enums_and_amounts():
    store = session_with_start()
    assert validate(transfer(customer={"id": "C-1"}), store) == (400, "MISSING_FIELD")
    assert validate(transfer(amount=True), store) == (400, "INVALID_FIELD")
    assert validate(transfer(amount=0), store) == (400, "INVALID_FIELD")
    assert validate(transfer(rail="SWIFT"), store) == (400, "INVALID_FIELD")
    assert validate(transfer(counterparty={"account_id": "X-1", "bank": "B", "name": "N"}), store) == (400, "MISSING_FIELD")
    assert validate(transfer(memo=7), store) == (400, "INVALID_FIELD")


def test_unknown_session_and_accounts():
    store = SessionStore()
    assert validate(transfer(), store) == (400, "UNKNOWN_SESSION")
    store = session_with_start()
    assert validate(transfer(account_id="A-999"), store) == (400, "UNKNOWN_ACCOUNT")
    assert validate(transfer(rail="INTERNAL", counterparty={"account_id": "A-999", "bank": "B", "name": "N", "first_seen": None}), store) == (400, "UNKNOWN_ACCOUNT")


def test_valid_null_exceptions():
    store = session_with_start()
    assert validate(transfer(), store) is None
