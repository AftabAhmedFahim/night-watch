from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_decide_session_start_acks():
    event = {
        "session_id": "SMOKE-1", "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
        "config": {"night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                   "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                   "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
                   "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}},
    }
    r = client.post("/decide", json=event)
    assert r.status_code == 200
    assert r.json() == ACK


def test_decide_malformed_json():
    r = client.post("/decide", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


def test_decide_non_object():
    r = client.post("/decide", content=b"[1,2]", headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


def test_decide_deeply_nested_json_is_malformed_not_500():
    r = client.post("/decide", content=b"[" * 100_000, headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


def test_decide_container_in_enum_field_is_400_not_500():
    start = {
        "session_id": "SMOKE-ENUM", "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
        "config": {"night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                   "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                   "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
                   "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}},
    }
    assert client.post("/decide", json=start).status_code == 200
    verdict = {"session_id": "SMOKE-ENUM", "seq": 2, "type": "ANALYST_VERDICT",
               "ts": "2026-12-10T22:31:00+06:00", "received_at": "2026-12-10T22:31:00+06:00",
               "ref_seq": 1, "verdict": ["FRAUD"]}
    r = client.post("/decide", json=verdict)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}
