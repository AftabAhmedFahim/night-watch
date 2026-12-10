"""Per-session in-order processing. Owner: Person C.

Spec: PS §6 (order, duplicates), §6.2 (gap timeout, late copies), §8.4 (409s, 422 takes its turn).
"""
from __future__ import annotations

from app.pipeline import process
from app.types import Event, Session


async def submit(session: Session, event: Event) -> tuple[int, dict]:
    """Put `event` in its place in the night and return its (status, body).

    - Duplicate of a stored seq (payload equal excluding received_at): replay the stored response,
      also for a seq that is still pending. Different payload: 409 PAYLOAD_MISMATCH.
    - seq already given up (night moved past it without it): 409 STALE_SEQ.
    - seq > next_seq: buffer; after config.gap_timeout_ms with next_seq still missing, give it up
      and continue. The timer must not run while next_seq is being processed.
    - seq == next_seq: process via pipeline.process, store (status, body) incl. 422, advance,
      then drain the buffer.
    Every call must answer within 8 s (PS §12).
    """
    async with session.lock:  # stub: no ordering yet, just serialise per session
        return await process(session, event)
