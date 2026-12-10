"""In-memory session store keyed by session_id (PS §2, §6). Owner: Person D.

Single process, single worker: this dict IS the database.
"""
from __future__ import annotations

from app.ledger import Ledger
from app.types import Session


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def create(self, session_id: str) -> Session:
        """Create an empty session. The pipeline fills config/ledger/ruleset on SESSION_START."""
        s = Session(session_id=session_id, ledger=Ledger())
        self._sessions[session_id] = s
        return s


store = SessionStore()
