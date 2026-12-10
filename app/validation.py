"""Request validation: the 400 errors of PS §8.4. Owner: Person C.

MALFORMED_JSON is returned by main.py before this is called (body not JSON / not an object).
409s (PAYLOAD_MISMATCH, STALE_SEQ) belong to the sequencer.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.session import SessionStore
from app.types import EVENT_TYPES, MONEY_OUT, parse_ts


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ENUMS = {
    "rail": {"NPSB", "BEFTN", "RTGS", "INTERNAL"},
    "segment": {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"},
    "age_band": {"18-25", "26-35", "36-45", "46-59", "60+"},
    "entry_mode": {"ONLINE", "POS"},
    "verdict": {"FRAUD", "LEGIT"},
}

_MONEY_EVENTS = MONEY_OUT | {"SALARY_CREDIT", "REMITTANCE_IN"}
_CUSTOMER_EVENTS = _MONEY_EVENTS | {
    "LOGIN", "DEVICE_CHANGE", "PASSWORD_RESET", "SIM_SWAP", "BENEFICIARY_ADD",
}
_REQUIRED = {
    "TRANSFER": {"customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"},
    "MFS_CASHOUT": {"customer", "account_id", "amount", "agent_id", "geo"},
    "CARD_TXN": {"customer", "account_id", "amount", "card_id", "merchant", "entry_mode"},
    "BILL_PAY": {"customer", "account_id", "amount", "biller_category"},
    "SALARY_CREDIT": {"customer", "account_id", "amount", "source"},
    "REMITTANCE_IN": {"customer", "account_id", "amount", "source_country"},
    "LOGIN": {"customer", "device_id", "geo", "success"},
    "DEVICE_CHANGE": {"customer", "old_device_id", "new_device_id"},
    "PASSWORD_RESET": {"customer", "device_id", "method"},
    "SIM_SWAP": {"customer"},
    "BENEFICIARY_ADD": {"customer", "beneficiary"},
    "ANALYST_VERDICT": {"ref_seq", "verdict"},
    "RULES_UPDATE": {"rules"},
    "SESSION_START": {"config"},
}


def _missing(body: dict, key: str) -> bool:
    return key not in body or body[key] is None


def _string(value: Any, *, prefix: str | None = None) -> bool:
    return type(value) is str and (prefix is None or value.startswith(prefix))


def _required(body: dict, keys: set[str]) -> tuple[int, str] | None:
    for key in keys:
        if _missing(body, key):
            return 400, "MISSING_FIELD"
    return None


def _object(value: Any) -> bool:
    return type(value) is dict


def _enum(value: Any, name: str) -> bool:
    """A str in the enum. Never `x in set` on a raw value: a list or dict is unhashable and would raise."""
    return type(value) is str and value in _ENUMS[name]


def _check_string_fields(body: dict, keys: set[str]) -> tuple[int, str] | None:
    for key in keys:
        if type(body.get(key)) is not str:
            return 400, "INVALID_FIELD"
    return None


def _check_customer(customer: Any) -> tuple[int, str] | None:
    if not _object(customer):
        return 400, "INVALID_FIELD"
    fields = {"id", "segment", "age_band", "account_age_days", "last_active_days", "avg_monthly_out", "home_geo"}
    err = _required(customer, fields)
    if err:
        return err
    if not _string(customer["id"], prefix="C-") or not _string(customer["home_geo"]):
        return 400, "INVALID_FIELD"
    if not _enum(customer["segment"], "segment") or not _enum(customer["age_band"], "age_band"):
        return 400, "INVALID_FIELD"
    for key in ("account_age_days", "last_active_days", "avg_monthly_out"):
        if type(customer[key]) is not int or customer[key] < 0:
            return 400, "INVALID_FIELD"
    return None


def _check_counterparty(value: Any, internal: bool = False) -> tuple[int, str] | None:
    if not _object(value):
        return 400, "INVALID_FIELD"
    fields = {"account_id", "bank", "name", "first_seen"}
    err = _required(value, fields - {"first_seen"})
    if err:
        return err
    if "first_seen" not in value:
        return 400, "MISSING_FIELD"
    if not _string(value["account_id"]):
        return 400, "INVALID_FIELD"
    # On INTERNAL, any string not in config.accounts is UNKNOWN_ACCOUNT (PS §8.4), checked in validate().
    if not internal and not (value["account_id"].startswith("A-") or value["account_id"].startswith("X-")):
        return 400, "INVALID_FIELD"
    if not _string(value["bank"]) or not _string(value["name"]):
        return 400, "INVALID_FIELD"
    first_seen = value["first_seen"]
    if first_seen is not None and (type(first_seen) is not str or not _DATE_RE.fullmatch(first_seen)):
        return 400, "INVALID_FIELD"
    if first_seen is not None:
        try:
            date.fromisoformat(first_seen)
        except ValueError:
            return 400, "INVALID_FIELD"
    return None


def _check_beneficiary(value: Any) -> tuple[int, str] | None:
    if not _object(value):
        return 400, "INVALID_FIELD"
    err = _required(value, {"account_id", "bank", "name"})
    if err:
        return err
    if not _string(value["account_id"]) or not _string(value["bank"]) or not _string(value["name"]):
        return 400, "INVALID_FIELD"
    return None


def _check_merchant(value: Any) -> tuple[int, str] | None:
    if not _object(value):
        return 400, "INVALID_FIELD"
    err = _required(value, {"id", "category", "country"})
    if err:
        return err
    return _check_string_fields(value, {"id", "category", "country"})


def _check_config(value: Any) -> tuple[int, str] | None:
    if not _object(value):
        return 400, "INVALID_FIELD"
    err = _required(value, {"night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"})
    if err:
        return err
    if parse_ts(value["night_start"]) is None or parse_ts(value["night_end"]) is None:
        return 400, "INVALID_FIELD"
    if type(value["hold_capacity_per_hour"]) is not int or value["hold_capacity_per_hour"] < 0:
        return 400, "INVALID_FIELD"
    if type(value["gap_timeout_ms"]) is not int or value["gap_timeout_ms"] <= 0:
        return 400, "INVALID_FIELD"
    if type(value["accounts"]) is not list or type(value["rules"]) is not dict:
        return 400, "INVALID_FIELD"
    for account in value["accounts"]:
        if not _object(account):
            return 400, "INVALID_FIELD"
        err = _required(account, {"account_id", "customer_id", "balance"})
        if err:
            return err
        if not _string(account["account_id"], prefix="A-") or not _string(account["customer_id"], prefix="C-"):
            return 400, "INVALID_FIELD"
        if type(account["balance"]) is not int or account["balance"] < 0:
            return 400, "INVALID_FIELD"
    return None


def _check_type_fields(body: dict, event_type: str) -> tuple[int, str] | None:
    err = _required(body, _REQUIRED.get(event_type, set()))
    if err:
        return err
    if event_type == "SESSION_START":
        return _check_config(body["config"])
    if event_type in {"RULES_UPDATE"}:
        return None if _object(body["rules"]) else (400, "INVALID_FIELD")
    if event_type == "ANALYST_VERDICT":
        return None if type(body["ref_seq"]) is int and body["ref_seq"] > 0 and _enum(body["verdict"], "verdict") else (400, "INVALID_FIELD")
    if event_type == "SESSION_END":
        return None
    if event_type in _CUSTOMER_EVENTS:
        err = _check_customer(body["customer"])
        if err:
            return err
    # account_id: only a non-string is INVALID_FIELD; any string not in config.accounts is UNKNOWN_ACCOUNT (PS §8.4).
    if event_type in _MONEY_EVENTS and (not _string(body["account_id"]) or type(body["amount"]) is not int or body["amount"] <= 0):
        return 400, "INVALID_FIELD"
    if event_type in _MONEY_EVENTS and event_type != "ANALYST_VERDICT":
        if event_type == "TRANSFER":
            if not _enum(body["rail"], "rail") or not _string(body["device_id"]) or not _string(body["geo"]):
                return 400, "INVALID_FIELD"
            err = _check_counterparty(body["counterparty"], internal=body["rail"] == "INTERNAL")
            if err:
                return err
        elif event_type == "CARD_TXN":
            if not _string(body["card_id"]) or not _enum(body["entry_mode"], "entry_mode"):
                return 400, "INVALID_FIELD"
            err = _check_merchant(body["merchant"])
            if err:
                return err
        elif event_type == "MFS_CASHOUT" and (not _string(body["agent_id"]) or not _string(body["geo"])):
            return 400, "INVALID_FIELD"
        elif event_type == "BILL_PAY" and not _string(body["biller_category"]):
            return 400, "INVALID_FIELD"
        elif event_type == "SALARY_CREDIT" and not _string(body["source"]):
            return 400, "INVALID_FIELD"
        elif event_type == "REMITTANCE_IN" and not _string(body["source_country"]):
            return 400, "INVALID_FIELD"
    if event_type == "LOGIN" and (not _string(body["device_id"]) or not _string(body["geo"]) or type(body["success"]) is not bool):
        return 400, "INVALID_FIELD"
    if event_type == "DEVICE_CHANGE" and (not _string(body["old_device_id"]) or not _string(body["new_device_id"])):
        return 400, "INVALID_FIELD"
    if event_type == "PASSWORD_RESET" and (not _string(body["device_id"]) or not _string(body["method"])):
        return 400, "INVALID_FIELD"
    if event_type == "BENEFICIARY_ADD":
        err = _check_beneficiary(body["beneficiary"])
        if err:
            return err
    # memo is listed only on TRANSFER and MFS_CASHOUT; elsewhere it is an unlisted field and ignored (PS §7.2, §7.3).
    if event_type in {"TRANSFER", "MFS_CASHOUT"} and body.get("memo") is not None and not _string(body["memo"]):
        return 400, "INVALID_FIELD"
    return None


def validate(body: dict, store: SessionStore) -> tuple[int, str] | None:
    """Return (400, code) for the first problem, or None if the event is valid.

    Order: envelope MISSING_FIELD/INVALID_FIELD -> UNKNOWN_TYPE -> type fields
    (MISSING_FIELD/INVALID_FIELD, PS §7.3-7.7) -> UNKNOWN_SESSION -> UNKNOWN_ACCOUNT.
    Null counts as missing, except counterparty.first_seen (PS §7.6) and memo (PS §7.3).
    Bools are not ints: use `type(x) is int`. Timestamps: app.types.parse_ts.
    An invalid event changes no state and does not take its seq's turn (PS §8.4).
    """
    if not isinstance(body, dict):
        return 400, "MALFORMED_JSON"
    for key in ("session_id", "seq", "type", "ts", "received_at"):
        if _missing(body, key):
            return 400, "MISSING_FIELD"
    if not _string(body["session_id"]) or type(body["seq"]) is not int or type(body["type"]) is not str:
        return 400, "INVALID_FIELD"
    ts = parse_ts(body["ts"])
    received_at = parse_ts(body["received_at"])
    if body["seq"] <= 0 or ts is None or received_at is None or received_at < ts:
        return 400, "INVALID_FIELD"
    if body["type"] not in EVENT_TYPES:
        return 400, "UNKNOWN_TYPE"
    err = _check_type_fields(body, body["type"])
    if err:
        return err
    if body["type"] != "SESSION_START" and store.get(body["session_id"]) is None:
        return 400, "UNKNOWN_SESSION"
    if body["type"] in _MONEY_EVENTS:
        session = store.get(body["session_id"])
        account_ids = {a["account_id"] for a in session.config.get("accounts", [])} if session else set()
        if body["account_id"] not in account_ids:
            return 400, "UNKNOWN_ACCOUNT"
        if body["type"] == "TRANSFER" and body["rail"] == "INTERNAL" and body["counterparty"]["account_id"] not in account_ids:
            return 400, "UNKNOWN_ACCOUNT"
    return None
