"""Replay a Night file against a running service and diff every response.

    python harness/replay.py <base_url> docs/Night_Watch_Night_0.json [--stagger-ms 50]

- session_id gets a unique suffix per run, so reruns never collide.
- Deliveries go in file order. wave "seq": sent alone, response awaited.
  Any other wave: consecutive deliveries with the same (wave, block) form one block, sent
  concurrently in the order of waves[block]["order"] (seqs), each `stagger` ms after the previous.
- Compares status, decision, reason_codes, matched_rules, actions, balance_after and every
  facts value with strict JSON types (True != 1). explanation is ignored.
Exit code 0 only if every delivery passes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid

import httpx

FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")
_ABSENT = object()
TIMEOUT_S = 8.0


def strict_eq(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(strict_eq(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(strict_eq(x, y) for x, y in zip(a, b))
    return a == b


def show(v) -> str:
    return "<absent>" if v is _ABSENT else json.dumps(v, ensure_ascii=False)


def diff(exp_status: int, exp: dict, status: int | None, got) -> list[str]:
    if status is None:
        return [f"no response: {got}"]
    out = []
    if status != exp_status:
        out.append(f"status: expected {exp_status}, got {status}")
    if not isinstance(got, dict):
        return out + [f"body is not a JSON object: {got!r}"]
    if "error" in exp:
        if not strict_eq(exp["error"], got.get("error", _ABSENT)):
            out.append(f"error: expected {show(exp['error'])}, got {show(got.get('error', _ABSENT))}")
        return out
    for f in FIELDS:
        e = exp.get(f)  # absent and null are equivalent for balance_after on non-money events
        g = got.get(f)
        if not strict_eq(e, g):
            out.append(f"{f}: expected {show(e)}, got {show(g)}")
    exp_facts = exp.get("facts") or {}
    got_facts = got.get("facts") if isinstance(got.get("facts"), dict) else {}
    for k, e in exp_facts.items():
        g = got_facts.get(k, _ABSENT)
        if g is _ABSENT or not strict_eq(e, g):
            out.append(f"facts[{k}]: expected {show(e)}, got {show(g)}")
    extra = sorted(set(got_facts) - set(exp_facts))
    if extra and exp_facts:
        out.append(f"(warn, not graded) extra facts: {extra}")
    return out


async def send(client: httpx.AsyncClient, url: str, event: dict, delay: float = 0.0):
    if delay:
        await asyncio.sleep(delay)
    t0 = time.perf_counter()
    try:
        r = await client.post(url, content=json.dumps(event), headers={"content-type": "application/json"})
    except httpx.HTTPError as e:
        return None, f"{type(e).__name__}: {e}", time.perf_counter() - t0
    try:
        body = r.json()
    except ValueError:
        body = r.text
    return r.status_code, body, time.perf_counter() - t0


def blocks(deliveries: list[dict]) -> list[list[int]]:
    """Group delivery indexes: each 'seq' delivery alone, consecutive same (wave, block) together."""
    groups: list[list[int]] = []
    last = None
    for i, d in enumerate(deliveries):
        key = None if d.get("wave", "seq") == "seq" else (d.get("wave"), d.get("block"))
        if key is not None and key == last:
            groups[-1].append(i)
        else:
            groups.append([i])
        last = key
    return groups


def send_order(idxs: list[int], deliveries: list[dict], waves: list[dict]) -> list[int]:
    """Delivery indexes in the order the wave says (by seq); unknown order -> file order."""
    block = deliveries[idxs[0]].get("block")
    order = waves[block].get("order") if isinstance(block, int) and block < len(waves) else None
    if not order:
        return idxs
    by_seq: dict[int, list[int]] = {}
    for i in idxs:
        by_seq.setdefault(deliveries[i]["event"].get("seq"), []).append(i)
    out = []
    for seq in order:
        if by_seq.get(seq):
            out.append(by_seq[seq].pop(0))
    out += [i for i in idxs if i not in out]  # anything the order didn't mention
    return out


async def run(base_url: str, path: str, stagger_ms: int, quiet: bool = False) -> tuple[int, int, list[dict]]:
    """Replay one night. Returns (passed, total, failures); failures carry idx, seq, type, problems."""
    with open(path, encoding="utf-8") as fh:
        night = json.load(fh)
    deliveries = night["deliveries"]
    waves = night.get("waves", [])
    suffix = f"-{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}"
    for d in deliveries:
        if "session_id" in d["event"]:
            d["event"]["session_id"] = str(d["event"]["session_id"]) + suffix

    url = base_url.rstrip("/") + "/decide"
    results: dict[int, tuple] = {}
    async with httpx.AsyncClient(timeout=TIMEOUT_S + 2) as client:
        for group in blocks(deliveries):
            if len(group) == 1 and deliveries[group[0]].get("wave", "seq") == "seq":
                i = group[0]
                results[i] = await send(client, url, deliveries[i]["event"])
                continue
            order = send_order(group, deliveries, waves)
            tasks = [send(client, url, deliveries[i]["event"], k * stagger_ms / 1000) for k, i in enumerate(order)]
            for i, res in zip(order, await asyncio.gather(*tasks)):
                results[i] = res

    passed, failures = 0, []
    say = (lambda *a: None) if quiet else print
    say(f"night {night.get('night')} ({path}), session suffix {suffix}")
    for i, d in enumerate(deliveries):
        status, body, secs = results[i]
        problems = diff(d.get("status", 200), d.get("body", {}), status, body)
        if secs > TIMEOUT_S:
            problems.append(f"slow: {secs:.2f}s > {TIMEOUT_S}s")
        hard = [p for p in problems if not p.startswith("(warn")]
        ev = d["event"]
        tag = f"#{i:<3} seq={ev.get('seq')!s:<4} {str(ev.get('type')):<16} {d.get('wave', 'seq'):<4} {secs*1000:6.0f}ms"
        say(f"{'PASS' if not hard else 'FAIL'} {tag}")
        for p in problems:
            say(f"       {p}")
        passed += not hard
        if hard:
            failures.append({"idx": i, "seq": ev.get("seq"), "type": ev.get("type"), "problems": hard})
    say(f"\n{passed}/{len(deliveries)} deliveries passed")
    return passed, len(deliveries), failures


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("night_file")
    ap.add_argument("--stagger-ms", type=int, default=50)
    a = ap.parse_args()
    passed, total, _ = asyncio.run(run(a.base_url, a.night_file, a.stagger_ms))
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
