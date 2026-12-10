"""Tests for sequencer. Owner: Person C."""

import asyncio

import pytest

from app import sequencer
from app.rules import compiler
from app.session import SessionStore
from app.types import Event, Session


TS = "2026-12-10T22:30:00+06:00"


def event(seq, session_id="S-1", **extra):
    body = {"session_id": session_id, "seq": seq, "type": "LOGIN", "ts": TS, "received_at": TS}
    body.update(extra)
    return Event.from_body(body)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def fake_process(monkeypatch):
    processed = []

    async def process(session, current):
        processed.append((session.session_id, current.seq))
        await asyncio.sleep(0)
        return 200, {"seq": current.seq}

    monkeypatch.setattr(sequencer, "process", process)
    return processed


def test_out_of_order_drains_in_sequence(fake_process):
    session = Session("S-1")
    session.next_seq = 3
    async def scenario():
        results = await asyncio.gather(sequencer.submit(session, event(4)), sequencer.submit(session, event(3)))
        return results
    assert run(scenario()) == [(200, {"seq": 4}), (200, {"seq": 3})]
    assert fake_process == [("S-1", 3), ("S-1", 4)]


def test_pending_and_stored_duplicates_replay(fake_process):
    session = Session("S-1")
    async def scenario():
        first = asyncio.create_task(sequencer.submit(session, event(1)))
        await asyncio.sleep(0)
        pending = await sequencer.submit(session, event(1, received_at="2026-12-10T22:31:00+06:00"))
        stored = await sequencer.submit(session, event(1, received_at="2026-12-10T22:32:00+06:00"))
        return await first, pending, stored
    first, pending, stored = run(scenario())
    assert first == pending == stored == (200, {"seq": 1})
    assert fake_process == [("S-1", 1)]


def test_payload_mismatch_and_gap_stale(fake_process):
    session = Session("S-1")
    async def scenario():
        ahead = asyncio.create_task(sequencer.submit(session, event(2)))
        await asyncio.sleep(1.65)
        result = await ahead
        stale = await sequencer.submit(session, event(1))
        mismatch = await sequencer.submit(session, event(2, type="DEVICE_CHANGE"))
        return result, stale, mismatch
    result, stale, mismatch = run(scenario())
    assert result == (200, {"seq": 2})
    assert stale == (409, {"error": "STALE_SEQ"})
    assert mismatch == (409, {"error": "PAYLOAD_MISMATCH"})
    assert fake_process == [("S-1", 2)]


def test_concurrent_requests_are_serialized(fake_process):
    session = Session("S-1")
    async def scenario():
        return await asyncio.gather(*(sequencer.submit(session, event(i)) for i in range(1, 31)))
    results = run(scenario())
    assert [body["seq"] for _, body in results] == list(range(1, 31))
    assert [seq for _, seq in fake_process] == list(range(1, 31))


def test_sessions_are_isolated(fake_process):
    first, second = Session("one"), Session("two")
    async def scenario():
        return await asyncio.gather(sequencer.submit(first, event(1, "one")), sequencer.submit(second, event(1, "two")))
    assert run(scenario()) == [(200, {"seq": 1}), (200, {"seq": 1})]
    assert {name for name, _ in fake_process} == {"one", "two"}


def test_rules_update_prewarm_survives_gap(monkeypatch):
    calls = []
    rules = {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}

    async def slow_compile(ruleset):
        calls.append(ruleset)
        await asyncio.sleep(5)
        return object()

    async def process(session, current):
        if current.type == "RULES_UPDATE":
            await compiler.compile_ruleset(current.payload["rules"])
        return 200, {"seq": current.seq}

    compiler._reset_state()
    monkeypatch.setattr(compiler, "_compile_uncached", slow_compile)
    monkeypatch.setattr(sequencer, "process", process)
    session = Session("S-1")
    session.config = {"gap_timeout_ms": 1500}

    async def scenario():
        started = asyncio.get_running_loop().time()
        update = asyncio.create_task(sequencer.submit(session, Event.from_body({
            "session_id": "S-1", "seq": 3, "type": "RULES_UPDATE", "ts": TS,
            "received_at": TS, "rules": rules,
        })))
        next_event = asyncio.create_task(sequencer.submit(session, event(4)))
        results = await asyncio.wait_for(asyncio.gather(update, next_event), 8)
        return asyncio.get_running_loop().time() - started, results

    elapsed, results = run(scenario())
    assert elapsed < 8
    assert results == [(200, {"seq": 3}), (200, {"seq": 4})]
    assert len(calls) == 1


def test_session_cleanup_uses_injected_clock_and_keeps_pending(monkeypatch):
    store = SessionStore()
    session = store.create("old")
    clock = [100.0]
    monkeypatch.setattr(sequencer, "_clock", lambda: clock[0])

    async def process(session, current):
        return 200, {"seq": current.seq}

    monkeypatch.setattr(sequencer, "process", process)

    async def finish():
        return await sequencer.submit(session, Event.from_body({
            "session_id": "old", "seq": 1, "type": "SESSION_END", "ts": TS, "received_at": TS,
        }))

    assert run(finish()) == (200, {"seq": 1})
    clock[0] = 100 + sequencer.SESSION_TTL_S - 1
    sequencer.cleanup_sessions(store)
    assert store.get("old") is session

    session.buffer[2] = ("pending", Event.from_body({
        "session_id": "old", "seq": 2, "type": "SESSION_END", "ts": TS, "received_at": TS,
    }), None)
    clock[0] += 1
    sequencer.cleanup_sessions(store)
    assert store.get("old") is session
    session.buffer.clear()
    sequencer.cleanup_sessions(store)
    assert store.get("old") is None


# --- regressions: final readiness audit ----------------------------------------------------------

def test_consecutive_lost_seqs_cost_one_gap_timeout(fake_process):
    """Seqs 3-7 lost, seq 8 buffered: all five are given up at once after one gap timeout (1500 ms),
    not one per timeout (7.5 s). Late copies then get STALE_SEQ (PS §6.2, §12)."""
    session = Session("S-1")
    session.config = {"gap_timeout_ms": 1500}
    session.next_seq = 3

    async def scenario():
        loop = asyncio.get_running_loop()
        started = loop.time()
        result = await sequencer.submit(session, event(8))
        elapsed = loop.time() - started
        late = [await sequencer.submit(session, event(seq)) for seq in (3, 5, 7)]
        return result, elapsed, late

    result, elapsed, late = run(scenario())
    assert result == (200, {"seq": 8})
    assert 1.4 <= elapsed < 2.0
    assert session.given_up == {3, 4, 5, 6, 7}
    assert session.next_seq == 9
    assert late == [(409, {"error": "STALE_SEQ"})] * 3
    assert fake_process == [("S-1", 8)]


def test_gap_gives_up_only_below_lowest_buffered(fake_process):
    """3-7 missing and 8 buffered, then 5 arrives before the timer fires: only 3 and 4 are given up,
    5 is processed, and the remaining gap (6, 7) gets its own timeout."""
    session = Session("S-1")
    session.config = {"gap_timeout_ms": 300}
    session.next_seq = 3

    async def scenario():
        eight = asyncio.create_task(sequencer.submit(session, event(8)))
        await asyncio.sleep(0.1)
        five = await sequencer.submit(session, event(5))
        return five, await eight

    five, eight = run(scenario())
    assert five == (200, {"seq": 5})
    assert eight == (200, {"seq": 8})
    assert session.given_up == {3, 4, 6, 7}
    assert fake_process == [("S-1", 5), ("S-1", 8)]


def test_idle_session_without_end_is_freed_after_two_hours(monkeypatch):
    store = SessionStore()
    session = store.create("idle")
    clock = [1000.0]
    monkeypatch.setattr(sequencer, "_clock", lambda: clock[0])

    async def process(session, current):
        return 200, {"seq": current.seq}

    monkeypatch.setattr(sequencer, "process", process)
    assert run(sequencer.submit(session, event(1, session_id="idle"))) == (200, {"seq": 1})   # no SESSION_END

    clock[0] = 1000 + sequencer.IDLE_TTL_S - 1
    sequencer.cleanup_sessions(store)
    assert store.get("idle") is session

    clock[0] = 1000 + sequencer.IDLE_TTL_S
    session.buffer[3] = ("pending", event(3, session_id="idle"), None)   # a pending future
    sequencer.cleanup_sessions(store)
    assert store.get("idle") is session
    session.buffer.clear()

    async def with_running_timer():
        timer = asyncio.create_task(asyncio.sleep(10))
        sequencer._gap_tasks[id(session)] = timer
        sequencer.cleanup_sessions(store)
        kept = store.get("idle") is session
        timer.cancel()
        sequencer._gap_tasks.pop(id(session), None)
        return kept

    assert run(with_running_timer())
    sequencer.cleanup_sessions(store)
    assert store.get("idle") is None
