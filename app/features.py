"""History features f.* as a data table (RL Â§1.6, Â§2)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.types import Event, MISSING

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


@dataclass(frozen=True)
class FeatureSpec:
    types: tuple[str, ...]
    key: str
    agg: str
    window: int | None = None
    field: str | None = None
    filter: Callable[[Event], bool] | None = None
    include_current: bool = False
    empty: Any = 0


def _amount_at_most_100(event: Event) -> bool:
    value = event.get("amount")
    return type(value) is int and value <= 100


def _amount_at_least_10000(event: Event) -> bool:
    value = event.get("amount")
    return type(value) is int and value >= 10000


def _failed(event: Event) -> bool:
    return event.get("success") is False


def _new_counterparty(event: Event) -> bool:
    return event.get("counterparty.first_seen") is MISSING


FEATURES: dict[str, FeatureSpec] = {
    "f.bills_20m": FeatureSpec(("BILL_PAY",), "account_id", "count", 20),
    "f.card_30m": FeatureSpec(("CARD_TXN",), "card_id", "count", 30),
    "f.card_cnt_5m": FeatureSpec(("CARD_TXN",), "card_id", "count", 5),
    "f.card_count_10m": FeatureSpec(("CARD_TXN",), "card_id", "count", 10),
    "f.card_txn_15m": FeatureSpec(("CARD_TXN",), "card_id", "count", 15),
    "f.small_card_10m": FeatureSpec(("CARD_TXN",), "card_id", "count", 10, filter=_amount_at_most_100),
    "f.cash_count_60m": FeatureSpec(("MFS_CASHOUT",), "customer.id", "count", 60),
    "f.cashouts_10m": FeatureSpec(("MFS_CASHOUT",), "account_id", "count", 10),
    "f.dev_big_60m": FeatureSpec(("TRANSFER", "MFS_CASHOUT"), "device_id", "count", 60, filter=_amount_at_least_10000),
    "f.dev_fail_30m": FeatureSpec(("LOGIN",), "device_id", "count", 30, filter=_failed),
    "f.failed_25m": FeatureSpec(("LOGIN",), "customer.id", "count", 25, filter=_failed),
    **{f"f.failed_logins_{n}m": FeatureSpec(("LOGIN",), "customer.id", "count", n, filter=_failed) for n in (20, 30, 45, 60)},
    "f.out_cnt_60m": FeatureSpec(OUT4, "account_id", "count", 60),
    **{f"f.out_count_{n}m": FeatureSpec(OUT4, "account_id", "count", n) for n in (10, 15, 20, 25, 30)},
    "f.agents_90m": FeatureSpec(("MFS_CASHOUT",), "account_id", "distinct", 90, "agent_id", include_current=True),
    "f.cp_senders_30m": FeatureSpec(("TRANSFER",), "counterparty.account_id", "distinct", 30, "account_id", include_current=True),
    "f.senders_15m": FeatureSpec(("TRANSFER",), "counterparty.account_id", "distinct", 15, "account_id", include_current=True),
    "f.senders_to_cp_60m": FeatureSpec(("TRANSFER",), "counterparty.account_id", "distinct", 60, "account_id", include_current=True),
    "f.payers_60m": FeatureSpec(("TRANSFER",), "counterparty.account_id", "distinct", 60, "account_id"),
    "f.dev_people_60m": FeatureSpec(("LOGIN", "TRANSFER"), "device_id", "distinct", 60, "customer.id"),
    "f.devices_60m": FeatureSpec(("LOGIN",), "customer.id", "distinct", 60, "device_id"),
    "f.cust_amt_60m": FeatureSpec(("TRANSFER", "LOGIN"), "customer.id", "sum", 60, "amount"),
    "f.out_new_sum_90m": FeatureSpec(("TRANSFER",), "account_id", "sum", 90, "amount", filter=_new_counterparty),
    "f.out_sum_30m_inc": FeatureSpec(OUT4, "account_id", "sum", 30, "amount", include_current=True),
    **{f"f.out_sum_{n}m": FeatureSpec(OUT4, "account_id", "sum", n, "amount") for n in (15, 30, 60, 90)},
    "f.card_max_120m": FeatureSpec(("CARD_TXN",), "card_id", "max", 120, "amount", include_current=True, empty=MISSING),
    "f.card_max_30m": FeatureSpec(("CARD_TXN",), "card_id", "max", 30, "amount", empty=MISSING),
    "f.cash_max_45m": FeatureSpec(("MFS_CASHOUT",), "account_id", "max", 45, "amount", empty=MISSING),
    "f.tr_max_60m": FeatureSpec(("TRANSFER",), "account_id", "max", 60, "amount", empty=MISSING),
    "f.mins_since_device_change": FeatureSpec(("DEVICE_CHANGE",), "customer.id", "mins_since"),
    "f.mins_since_fail": FeatureSpec(("LOGIN",), "customer.id", "mins_since", filter=_failed),
    "f.mins_since_login": FeatureSpec(("LOGIN",), "customer.id", "mins_since", filter=lambda e: e.get("success") is True),
    "f.mins_since_out": FeatureSpec(OUT4, "account_id", "mins_since"),
    "f.mins_since_reset": FeatureSpec(("PASSWORD_RESET",), "customer.id", "mins_since"),
    "f.mins_since_sim_swap": FeatureSpec(("SIM_SWAP",), "customer.id", "mins_since"),
    "f.last_memo": FeatureSpec(("TRANSFER",), "account_id", "last_value", field="memo"),
    "f.last_out_memo": FeatureSpec(("TRANSFER", "MFS_CASHOUT"), "account_id", "last_value", field="memo"),
    "f.last_reset_method": FeatureSpec(("PASSWORD_RESET",), "customer.id", "last_value", field="method"),
    "f.new_device": FeatureSpec(("DEVICE_CHANGE",), "customer.id", "last_value", field="new_device_id"),
}


def _strict_equal(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


def compute(name: str, event: Event, history: list[Event]) -> Any:
    spec = FEATURES.get(name)
    if spec is None:
        return MISSING
    current_key = event.get(spec.key)
    if current_key is MISSING:
        return MISSING

    def qualifies(candidate: Event) -> bool:
        return (candidate.type in spec.types
                and _strict_equal(candidate.get(spec.key), current_key)
                and (spec.filter is None or spec.filter(candidate)))

    candidates = [past for past in history if qualifies(past)]
    if spec.window is not None:
        start = event.ts - __import__("datetime").timedelta(minutes=spec.window)
        candidates = [past for past in candidates if start <= past.ts <= event.ts]
    if spec.include_current and qualifies(event):
        candidates.append(event)

    if spec.agg == "count":
        return len(candidates)
    if spec.agg == "sum":
        return sum(value for value in (candidate.get(spec.field) for candidate in candidates) if type(value) is int)
    if spec.agg == "max":
        values = [candidate.get(spec.field) for candidate in candidates]
        values = [value for value in values if type(value) is int]
        return max(values) if values else spec.empty
    if spec.agg == "distinct":
        values = [candidate.get(spec.field) for candidate in candidates]
        distinct: list[Any] = []
        for value in values:
            if value is not MISSING and not any(_strict_equal(value, seen) for seen in distinct):
                distinct.append(value)
        return len(distinct)
    if spec.agg == "mins_since":
        if not candidates:
            return MISSING
        latest = max(candidates, key=lambda candidate: candidate.ts)
        return int((event.ts - latest.ts).total_seconds() // 60)
    if spec.agg == "last_value":
        if not candidates:
            return MISSING
        return max(candidates, key=lambda candidate: candidate.ts).get(spec.field)
    return MISSING
