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


# --- regressions: final readiness audit ----------------------------------------------------------

CUSTOMER = {"id": "C-1", "segment": "GENERAL", "age_band": "26-35",
            "account_age_days": 10, "last_active_days": 1, "avg_monthly_out": 0, "home_geo": "Dhaka"}


def event_body(type_, seq=3, **fields):
    return {"session_id": "S-1", "seq": seq, "type": type_, "ts": TS, "received_at": TS, **fields}


def card(**overrides):
    return event_body("CARD_TXN", **{"customer": dict(CUSTOMER), "account_id": "A-1", "amount": 10, "card_id": "K-1",
                                      "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
                                      "entry_mode": "POS", **overrides})


def cashout(**overrides):
    return event_body("MFS_CASHOUT", **{"customer": dict(CUSTOMER), "account_id": "A-1", "amount": 10,
                                         "agent_id": "AG-1", "geo": "Dhaka", **overrides})


def login(**overrides):
    return event_body("LOGIN", **{"customer": dict(CUSTOMER), "device_id": "D-1", "geo": "Dhaka", "success": False,
                                   **overrides})


def verdict(**overrides):
    return event_body("ANALYST_VERDICT", **{"ref_seq": 2, "verdict": "FRAUD", **overrides})


def test_unhashable_enum_values_are_invalid_not_a_crash():
    """A list or object in an enum field once raised TypeError (500). It is INVALID_FIELD (PS §8.4)."""
    store = session_with_start()
    for bad in ([], ["NPSB"], {}, {"a": 1}, True, 5):
        assert validate(transfer(rail=bad), store) == (400, "INVALID_FIELD"), bad
        assert validate(transfer(customer={**CUSTOMER, "segment": bad}), store) == (400, "INVALID_FIELD"), bad
        assert validate(transfer(customer={**CUSTOMER, "age_band": bad}), store) == (400, "INVALID_FIELD"), bad
        assert validate(card(entry_mode=bad), store) == (400, "INVALID_FIELD"), bad
        assert validate(verdict(verdict=bad), store) == (400, "INVALID_FIELD"), bad
    assert validate(card(), store) is None
    assert validate(verdict(), store) is None


def test_every_field_with_container_values_never_raises():
    """Sweep: put a list, an object and a bool in every top-level and nested field of each event shape.
    validate() must always return None or a 400 code, never raise."""
    store = session_with_start()
    bases = [transfer(), card(), cashout(), login(), verdict(), start_body(),
             event_body("BILL_PAY", customer=dict(CUSTOMER), account_id="A-1", amount=10, biller_category="GAS"),
             event_body("BENEFICIARY_ADD", customer=dict(CUSTOMER),
                        beneficiary={"account_id": "X-1", "bank": "B", "name": "N"})]
    for base in bases:
        for key, value in base.items():
            nested = [(key, None)] + ([(key, k) for k in value] if type(value) is dict else [])
            for outer, inner in nested:
                for bad in ([], [1], {}, {"x": [1]}, True):
                    body = {**base, outer: dict(base[outer])} if inner else dict(base)
                    if inner:
                        body[outer][inner] = bad
                    else:
                        body[outer] = bad
                    result = validate(body, store)
                    assert result is None or (result[0] == 400 and type(result[1]) is str), (outer, inner, bad)


def test_string_account_id_not_in_accounts_is_unknown_account():
    """PS §8.4: UNKNOWN_ACCOUNT is 'not in config.accounts', whatever the prefix. Only a non-string is INVALID_FIELD."""
    store = session_with_start()
    for account_id in ("A-999", "X-1", "B-7", ""):
        assert validate(transfer(account_id=account_id), store) == (400, "UNKNOWN_ACCOUNT"), account_id
        assert validate(cashout(account_id=account_id), store) == (400, "UNKNOWN_ACCOUNT"), account_id
    for account_id in (5, True, ["A-1"], {"id": "A-1"}):
        assert validate(transfer(account_id=account_id), store) == (400, "INVALID_FIELD"), account_id
    internal = {"bank": "B", "name": "N", "first_seen": None}
    for payee in ("X-771", "Z-1"):
        body = transfer(rail="INTERNAL", counterparty={"account_id": payee, **internal})
        assert validate(body, store) == (400, "UNKNOWN_ACCOUNT"), payee
    assert validate(transfer(rail="INTERNAL", counterparty={"account_id": "A-1", **internal}), store) is None


def test_memo_checked_only_where_listed():
    """PS §7.3: memo is listed on TRANSFER and MFS_CASHOUT only; on other types it is an unlisted field (PS §7.2)."""
    store = session_with_start()
    assert validate(transfer(memo=7), store) == (400, "INVALID_FIELD")
    assert validate(cashout(memo=7), store) == (400, "INVALID_FIELD")
    assert validate(cashout(memo=None), store) is None
    assert validate(cashout(), store) is None
    assert validate(login(memo=5), store) is None
    assert validate(card(memo={"x": 1}), store) is None
