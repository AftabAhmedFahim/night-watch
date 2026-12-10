from datetime import datetime

from app.features import FEATURES, compute
from app.types import Event, MISSING


def event(seq, minute, kind="CARD_TXN", **fields):
    return Event(seq, kind, datetime(2026, 12, 10, 22, minute), {"type": kind, **fields})


def test_all_expanded_feature_keywords_are_present():
    assert len(FEATURES) == 49


def test_window_includes_exact_start_but_not_one_second_before():
    current = event(3, 30, account_id="A-1", card_id="C-1", amount=10)
    edge = event(1, 0, account_id="A-1", card_id="C-1", amount=10)
    outside = Event(2, "CARD_TXN", datetime(2026, 12, 10, 21, 59, 59),
                    {"type": "CARD_TXN", "account_id": "A-1", "card_id": "C-1", "amount": 10})
    assert compute("f.card_30m", current, [edge, outside]) == 1


def test_distinct_include_current_uses_strict_value_types():
    current = event(3, 30, kind="MFS_CASHOUT", account_id="A-1", agent_id="2")
    earlier = event(1, 29, kind="MFS_CASHOUT", account_id="A-1", agent_id=2)
    assert compute("f.agents_90m", current, [earlier]) == 2


def test_missing_current_key_is_missing():
    current = event(1, 30, kind="TRANSFER", account_id="A-1")
    assert compute("f.card_30m", current, []) is MISSING
