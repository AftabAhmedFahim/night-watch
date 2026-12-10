"""Read-only debug dashboard. Mounted by main.py only when DEBUG_UI=1.

Copies data out of the session store. Never mutates state, never takes a lock,
never calls the compiler or the LLM. Anything not tracked by core code is null.
"""
from __future__ import annotations

import copy
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.session import store
from app.types import Session

router = APIRouter()
_DASHBOARD = Path(__file__).parent / "static" / "dashboard.html"


def _all() -> list[Session]:
    return list(store._sessions.values())


def _stored(s: Session) -> list[tuple[int, object]]:
    return sorted(dict(s.stored).items())


def _ended(s: Session) -> bool:
    return any(r.payload.get("type") == "SESSION_END" for _, r in _stored(s))


def _open_holds(s: Session) -> list[dict]:
    if s.ledger is None:
        return []
    return [{"seq": h.seq, "account_id": h.account_id, "amount": h.amount}
            for h in sorted(list(s.ledger.holds.values()), key=lambda h: h.seq) if h.open]


def _rule_texts(s: Session, version: str) -> dict[str, str]:
    """Rule text by id for the live version, from the SESSION_START config or an accepted RULES_UPDATE."""
    sources = [s.config.get("rules")] + [r.payload.get("rules") for _, r in _stored(s)
                                         if r.payload.get("type") == "RULES_UPDATE" and r.status == 200]
    texts: dict[str, str] = {}
    for src in sources:
        if isinstance(src, dict) and str(src.get("version", "")) == version:
            texts = {r.get("id"): r.get("text") for r in (src.get("rules") or []) if isinstance(r, dict)}
    return texts


def _ruleset(s: Session) -> dict | None:
    rs = s.ruleset
    if rs is None:
        return None
    texts = _rule_texts(s, rs.version)
    return {
        "version": rs.version,
        "default": {"decision": rs.default_decision, "reason": rs.default_reason},
        "rules": [{"id": r.id, "priority": r.priority, "enabled": r.enabled, "text": texts.get(r.id),
                   "compiled_when": copy.deepcopy(r.when), "decision": r.decision, "reason": r.reason,
                   "freeze": r.freeze, "stop": r.stop} for r in list(rs.rules)],
    }


def _event(seq: int, r) -> dict:
    p, b = r.payload, r.body
    return {"seq": seq, "type": p.get("type"), "ts": p.get("ts"), "status": r.status,
            "decision": b.get("decision"), "reason_codes": copy.deepcopy(b.get("reason_codes")),
            "matched_rules": copy.deepcopy(b.get("matched_rules")), "actions": copy.deepcopy(b.get("actions")),
            "balance_after": b.get("balance_after"), "facts": copy.deepcopy(b.get("facts")),
            "explanation": b.get("explanation"), "error": b.get("error"),
            "amount": p.get("amount"), "rail": p.get("rail")}


@router.get("/dashboard")
async def dashboard():
    return FileResponse(_DASHBOARD, media_type="text/html")


@router.get("/debug/sessions")
async def sessions():
    return [{"session_id": s.session_id, "events_processed": len(s.stored), "next_seq": s.next_seq,
             "ended": _ended(s), "frozen_count": len(s.ledger.frozen) if s.ledger else 0,
             "open_holds": len(_open_holds(s))} for s in _all()]


@router.get("/debug/sessions/{session_id}")
async def session_detail(session_id: str):
    s = store.get(session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="unknown session")
    ledger = s.ledger
    opening = {a.get("account_id"): a.get("balance") for a in (s.config.get("accounts") or []) if isinstance(a, dict)}
    accounts = [{"account_id": a.account_id, "opening_balance": opening.get(a.account_id), "available": a.balance}
                for a in list(ledger.accounts.values())] if ledger else []
    return {
        "events": [_event(seq, r) for seq, r in _stored(s)],
        "accounts": accounts,
        "open_holds": _open_holds(s),
        "frozen": sorted(ledger.frozen) if ledger else [],
        "hold_capacity": {"per_hour_limit": s.config.get("hold_capacity_per_hour"),
                          "used_by_hour": dict(ledger.capacity_used) if ledger else {}},
        "ruleset": _ruleset(s),
        "sequencer": {"next_seq": s.next_seq, "buffered": sorted(s.buffer), "given_up": sorted(s.given_up),
                      "duplicates_served": None},
    }
