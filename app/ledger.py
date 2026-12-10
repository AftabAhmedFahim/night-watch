"""Bank state of one night: balances, holds, capacity, freezes, fraud payees. Owner: Person D.

Spec: PS §10.1 (money in/out), §10.3 (hold capacity), §10.4 (verdicts), §10.5 (freeze).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.types import Account


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_to: str | None = None   # receiving A- account of an INTERNAL transfer
    open: bool = True


@dataclass
class Ledger:
    accounts: dict[str, Account] = field(default_factory=dict)
    holds: dict[int, Hold] = field(default_factory=dict)          # seq -> hold
    capacity_used: dict[str, int] = field(default_factory=dict)   # Dhaka hour key -> holds used
    frozen: set[str] = field(default_factory=set)
    fraud_payees: set[str] = field(default_factory=set)           # counterparty.account_id with a FRAUD verdict

    def open(self, config: dict) -> None:
        """Load config.accounts with opening balances (PS §7.7, §10.1)."""
        raise NotImplementedError

    def available(self, account_id: str) -> int:
        """Available balance: after approved debits, reserved holds and credits (PS §10.1)."""
        raise NotImplementedError

    def credit(self, account_id: str, amount: int) -> None:
        """Money in. Always credited, even to a frozen account (PS §10.1, §10.5)."""
        raise NotImplementedError

    def debit(self, account_id: str, amount: int) -> None:
        """APPROVE on a money-out event (PS §10.1)."""
        raise NotImplementedError

    def reserve(self, hold: Hold) -> None:
        """HOLD reserves the amount until a verdict (PS §10.1)."""
        raise NotImplementedError

    @staticmethod
    def hour_key(ts: datetime) -> str:
        """Capacity bucket: the Dhaka-clock hour of the event's ts (PS §10.3)."""
        raise NotImplementedError

    def capacity_left(self, ts: datetime, per_hour: int) -> bool:
        """True if this hour still has hold capacity (PS §10.3, step 5 of §10.2)."""
        raise NotImplementedError

    def use_capacity(self, ts: datetime) -> None:
        """Only a final HOLD uses capacity; it never comes back that hour (PS §10.3)."""
        raise NotImplementedError

    def apply_verdict(self, ref_seq: int, verdict: str, ref_event_payload: dict | None) -> None:
        """PS §10.4: FRAUD releases an open hold, LEGIT captures it (+ INTERNAL credit).
        FRAUD on any TRANSFER marks its payee as confirmed fraud, whatever we decided."""
        raise NotImplementedError

    def freeze(self, account_id: str) -> None:
        """Permanent for the night (PS §10.5)."""
        raise NotImplementedError
