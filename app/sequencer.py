"""Per-session in-order processing. Owner: Person C.

Spec: PS §6 (order, duplicates), §6.2 (gap timeout, late copies), §8.4 (409s, 422 takes its turn).
"""
from __future__ import annotations

import asyncio
import json
import time

from app.pipeline import process
from app.rules import compiler
from app.session import store as session_store
from app.types import Event, Session, StoredResponse, error_body


_drainers: dict[int, asyncio.Task] = {}
_gap_tasks: dict[int, asyncio.Task] = {}
_prewarm_tasks: set[asyncio.Task] = set()
_ended_at: dict[int, float] = {}
_clock = time.monotonic
SESSION_TTL_S = 30 * 60


def _canonical(event: Event) -> str:
    payload = dict(event.payload)
    payload.pop("received_at", None)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _same_payload(left: str, right: str) -> bool:
    return left == right


def _ensure_drain(session: Session) -> None:
    key = id(session)
    task = _drainers.get(key)
    if task is None or task.done():
        _drainers[key] = asyncio.create_task(_drain(session))


def _start_gap_timer(session: Session) -> None:
    key = id(session)
    task = _gap_tasks.get(key)
    if task is None or task.done():
        timeout_ms = session.config.get("gap_timeout_ms", 1500)
        _gap_tasks[key] = asyncio.create_task(_gap_timeout(session, timeout_ms / 1000))


def _cancel_gap_timer(session: Session) -> None:
    task = _gap_tasks.pop(id(session), None)
    if task is not None and task is not asyncio.current_task():
        task.cancel()


def _prewarm(event: Event) -> None:
    ruleset = None
    if event.type == "SESSION_START":
        ruleset = event.payload["config"]["rules"]
    elif event.type == "RULES_UPDATE":
        ruleset = event.payload["rules"]
    if ruleset is None:
        return
    task = asyncio.create_task(compiler.compile_ruleset(ruleset))
    _prewarm_tasks.add(task)

    def finish(completed: asyncio.Task) -> None:
        _prewarm_tasks.discard(completed)
        if not completed.cancelled():
            completed.exception()  # consume CompileError; pipeline reports it at its seq

    task.add_done_callback(finish)


def cleanup_sessions(store=session_store, now: float | None = None) -> None:
    """Lazily drop completed sessions that have been idle for 30 minutes."""
    current = _clock() if now is None else now
    for session_id, session in list(store._sessions.items()):
        ended = _ended_at.get(id(session))
        if ended is None or current - ended < SESSION_TTL_S:
            continue
        gap = _gap_tasks.get(id(session))
        if session.buffer or (gap is not None and not gap.done()):
            continue
        store._sessions.pop(session_id, None)
        _ended_at.pop(id(session), None)
        _drainers.pop(id(session), None)
        _gap_tasks.pop(id(session), None)


async def _gap_timeout(session: Session, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
        async with session.lock:
            if session.next_seq not in session.buffer and session.buffer:
                session.given_up.add(session.next_seq)
                session.next_seq += 1
                _ensure_drain(session)
    finally:
        _gap_tasks.pop(id(session), None)


async def _drain(session: Session) -> None:
    key = id(session)
    current = asyncio.current_task()
    try:
        while True:
            async with session.lock:
                pending = session.buffer.get(session.next_seq)
                if pending is None:
                    if session.buffer:
                        _start_gap_timer(session)
                    else:
                        _cancel_gap_timer(session)
                    return
                _cancel_gap_timer(session)
            canonical, event, future = pending
            try:
                result = await process(session, event)
            except Exception:
                # Pipeline is expected to return a status/body. Keep a malformed
                # implementation error from leaving a pending request forever.
                result = 500, error_body("INTERNAL_ERROR")
            async with session.lock:
                session.buffer.pop(event.seq, None)
                session.stored[event.seq] = StoredResponse(
                    payload=json.loads(canonical), status=result[0], body=result[1]
                )
                if event.type == "SESSION_END":
                    _ended_at[id(session)] = _clock()
                session.next_seq += 1
                if not future.done():
                    future.set_result(result)
    finally:
        if _drainers.get(key) is current:
            _drainers.pop(key, None)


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
    canonical = _canonical(event)
    if event.type == "SESSION_START":
        cleanup_sessions()
    async with session.lock:
        stored = session.stored.get(event.seq)
        if stored is not None:
            if _same_payload(canonical, json.dumps(stored.payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)):
                return stored.status, stored.body
            return 409, error_body("PAYLOAD_MISMATCH")

        pending = session.buffer.get(event.seq)
        if pending is not None:
            if _same_payload(canonical, pending[0]):
                future = pending[2]
            else:
                return 409, error_body("PAYLOAD_MISMATCH")
        elif event.seq in session.given_up or event.seq < session.next_seq:
            return 409, error_body("STALE_SEQ")
        else:
            future = asyncio.get_running_loop().create_future()
            _prewarm(event)
            session.buffer[event.seq] = (canonical, event, future)
            _ensure_drain(session)
    return await future
