"""History features f.* as a data table (RL §1.6, §2 Features). Owner: Person B.

One FeatureSpec per keyword (expand {N} windows into separate keywords).
Anything not in FEATURES is MISSING (RL §1.6 item 5).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.types import MISSING, Event

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


@dataclass(frozen=True)
class FeatureSpec:
    types: tuple[str, ...]                 # event types that count
    key: str                               # dotted path shared with the current event, e.g. "account_id"
    agg: str                               # count | sum | max | distinct | mins_since | last_value
    window: int | None = None              # minutes, ts in [t - W, t]; None = whole night
    field: str | None = None               # summed / maxed / distinct / last_value path
    filter: Callable[[Event], bool] | None = None
    include_current: bool = False
    empty: Any = 0                         # value when nothing counts: 0 or MISSING


FEATURES: dict[str, FeatureSpec] = {
    # Person B: fill from PRD.md "Features" (copied from RL §2). Example shape:
    # "f.out_count_10m": FeatureSpec(OUT4, "account_id", "count", window=10),
}


def compute(name: str, event: Event, history: list[Event]) -> Any:
    """Value of feature `name` for `event`, from `history` (earlier processed events, seq order).

    RL §1.6: same key value as the current event (current has none -> MISSING; a past event
    with none never counts); window inclusive both ends; mins_since rounds down;
    include_current adds the current event if it qualifies.
    """
    raise NotImplementedError
