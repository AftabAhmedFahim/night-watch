"""Shared contracts. Change this file only after telling the whole team.

Spec refs: PS = Night_Watch_Problem_Statement.pdf, RL = Night_Watch_Rule_Language.pdf.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class _Missing:
    """A fact that is absent, null, undefined or not applicable (RL §1.4, §1.5)."""

    _inst = None

    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Any = _Missing()

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}                            # PS §10.1
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}          # PS §10.1
EVENT_TYPES = MONEY_IN | MONEY_OUT | {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "DEVICE_CHANGE", "LOGIN", "PASSWORD_RESET",
    "RULES_UPDATE", "SESSION_END", "SESSION_START", "SIM_SWAP",
}                                                                        # PS §7.3

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")


def parse_ts(value: Any) -> datetime | None:
    """Strict timestamp parse, PS §7.2: exactly YYYY-MM-DDTHH:MM:SS+06:00. None if invalid."""
    if type(value) is not str or not _TS_RE.match(value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass
class Event:
    """One valid event. `payload` is the request body exactly as received (incl. received_at)."""

    seq: int
    type: str
    ts: datetime
    payload: dict

    @classmethod
    def from_body(cls, body: dict) -> "Event":
        return cls(seq=body["seq"], type=body["type"], ts=parse_ts(body["ts"]), payload=body)

    def get(self, path: str) -> Any:
        """Dotted-path lookup, e.g. 'customer.id'. Absent or null -> MISSING (RL §1.5.1)."""
        cur: Any = self.payload
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return MISSING
            cur = cur[part]
        return MISSING if cur is None else cur


@dataclass
class Account:
    """An A- account of the night (PS §7.7). `balance` is the available balance (PS §10.1)."""

    account_id: str
    customer_id: str
    balance: int


@dataclass
class CompiledRule:
    """One compiled rule, RL §1.1 (`when` is the condition JSON exactly as in RL §1.1)."""

    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str          # APPROVE | HOLD | DECLINE
    reason: str            # fraud family or NONE (PS §8.3)
    freeze: bool = False   # only on DECLINE rules (RL §1.2)
    stop: bool = False


@dataclass
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule] = field(default_factory=list)


@dataclass
class RuleResult:
    """Output of the rule engine (PS §10.2 step 4), before capacity/freeze steps."""

    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool            # a matched DECLINE rule had freeze: true
    facts: dict[str, Any]   # every non-event.* fact read by any enabled rule; None for MISSING


@dataclass
class StoredResponse:
    """What a seq got, for duplicate replay (PS §6). payload excludes received_at."""

    payload: dict
    status: int
    body: dict


@dataclass
class Session:
    """All state of one night (PS §2). Nothing is shared between sessions."""

    session_id: str
    config: dict = field(default_factory=dict)
    ruleset: CompiledRuleset | None = None
    history: list[Event] = field(default_factory=list)   # valid processed events, seq order (RL §1.6)
    ledger: Any = None                                   # app.ledger.Ledger (Person D)
    # --- sequencer state (Person C) ---
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_seq: int = 1
    stored: dict[int, StoredResponse] = field(default_factory=dict)
    given_up: set[int] = field(default_factory=set)
    buffer: dict[int, Any] = field(default_factory=dict)


def ack() -> dict:
    """The plain ACK, PS §8.2."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def error_body(code: str) -> dict:
    """Error body, PS §8.4."""
    return {"error": code}
