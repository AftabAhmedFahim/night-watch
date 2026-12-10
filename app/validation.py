"""Request validation: the 400 errors of PS §8.4. Owner: Person C.

MALFORMED_JSON is returned by main.py before this is called (body not JSON / not an object).
409s (PAYLOAD_MISMATCH, STALE_SEQ) belong to the sequencer.
"""
from __future__ import annotations

from app.session import SessionStore


def validate(body: dict, store: SessionStore) -> tuple[int, str] | None:
    """Return (400, code) for the first problem, or None if the event is valid.

    Order: envelope MISSING_FIELD/INVALID_FIELD -> UNKNOWN_TYPE -> type fields
    (MISSING_FIELD/INVALID_FIELD, PS §7.3-7.7) -> UNKNOWN_SESSION -> UNKNOWN_ACCOUNT.
    Null counts as missing, except counterparty.first_seen (PS §7.6) and memo (PS §7.3).
    Bools are not ints: use `type(x) is int`. Timestamps: app.types.parse_ts.
    An invalid event changes no state and does not take its seq's turn (PS §8.4).
    """
    return None  # stub: everything is valid until Person C implements this
