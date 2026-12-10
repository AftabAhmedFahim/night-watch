"""The decision pipeline. Owner: Person D.

Spec: PS §10.2 (steps 1-7), §10.1, §10.3-10.5, RL §1.8 (compile failure).
Called by the sequencer exactly once per new valid event, in seq order.
"""
from __future__ import annotations

from app.types import Event, Session, ack


async def process(session: Session, event: Event) -> tuple[int, dict]:
    """Route one event and return (status, body). The sequencer stores and replays it.

    - SESSION_START: session.config = config, ledger.open(config), compile config.rules.
      On CompileError -> 422 COMPILATION_FAILED; the night exists with no rules, so every
      rule-engine event gets the ruleset's default (RL §1.8).
    - RULES_UPDATE: compile; on success replace the ruleset; on failure 422 and keep the old one.
    - Money events: steps 1-7 of PS §10.2. Response has balance_after and explanation;
      facts only if step 4 ran. Explanation is a template, never the LLM.
    - ANALYST_VERDICT: ledger.apply_verdict (PS §10.4), then plain ACK.
    - Every other event: plain ACK.
    Every valid processed event (any decision, any type, incl. 422) is appended to session.history.
    """
    return 200, ack()  # stub
