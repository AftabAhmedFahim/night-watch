"""Bank state of one night: balances, holds, capacity, freezes, fraud payees. Owner: Person D.

Spec: PS §10.1 (money in/out), §10.3 (hold capacity), §10.4 (verdicts), §10.5 (freeze).
Account.balance is always the *available* balance (holds already subtracted).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.types import Account

DHAKA = timezone(timedelta(hours=6))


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
    capacity_used: dict[str, int] = field(default_factory=dict)   # Dhaka hour key -> final HOLDs
    frozen: set[str] = field(default_factory=set)
    fraud_payees: set[str] = field(default_factory=set)           # counterparty.account_id with a FRAUD verdict

    def open(self, config: dict) -> None:
        """Load config.accounts with opening balances (PS §7.7, §10.1)."""
        for a in config.get("accounts", []):
            self.accounts[a["account_id"]] = Account(a["account_id"], a["customer_id"], a["balance"])

    def available(self, account_id: str) -> int:
        """Available balance: after approved debits, reserved holds and credits (PS §10.1)."""
        return self.accounts[account_id].balance

    def credit(self, account_id: str, amount: int) -> None:
        """Money in. Always credited, even to a frozen account (PS §10.1, §10.5)."""
        self.accounts[account_id].balance += amount

    def debit(self, account_id: str, amount: int) -> None:
        """APPROVE on a money-out event (PS §10.1)."""
        self.accounts[account_id].balance -= amount

    def reserve(self, hold: Hold) -> None:
        """HOLD reserves the amount until a verdict (PS §10.1)."""
        self.accounts[hold.account_id].balance -= hold.amount
        self.holds[hold.seq] = hold

    @staticmethod
    def hour_key(ts: datetime) -> str:
        """Capacity bucket: the Dhaka-clock hour of the event's ts (PS §10.3)."""
        return ts.astimezone(DHAKA).strftime("%Y-%m-%dT%H")

    def capacity_left(self, ts: datetime, per_hour: int) -> bool:
        """True if this hour still has hold capacity (PS §10.3, step 5 of §10.2)."""
        return self.capacity_used.get(self.hour_key(ts), 0) < per_hour

    def use_capacity(self, ts: datetime) -> None:
        """Only a final HOLD uses capacity; it never comes back that hour (PS §10.3)."""
        k = self.hour_key(ts)
        self.capacity_used[k] = self.capacity_used.get(k, 0) + 1

    def apply_verdict(self, ref_seq: int, verdict: str, ref_event_payload: dict | None) -> None:
        """PS §10.4: FRAUD releases an open hold, LEGIT captures it (+ INTERNAL credit).
        FRAUD on any processed TRANSFER marks its payee as confirmed fraud, whatever we decided.
        ref_event_payload is the processed event at ref_seq, or None if never processed."""
        hold = self.holds.get(ref_seq)
        if hold is not None and hold.open:
            hold.open = False
            if verdict == "FRAUD":
                self.accounts[hold.account_id].balance += hold.amount   # released
            elif verdict == "LEGIT" and hold.internal_to is not None:
                self.credit(hold.internal_to, hold.amount)              # captured; reservation stays debited
        if verdict == "FRAUD" and ref_event_payload is not None and ref_event_payload.get("type") == "TRANSFER":
            payee = (ref_event_payload.get("counterparty") or {}).get("account_id")
            if payee is not None:
                self.fraud_payees.add(payee)

    def freeze(self, account_id: str) -> None:
        """Permanent for the night (PS §10.5)."""
        self.frozen.add(account_id)
