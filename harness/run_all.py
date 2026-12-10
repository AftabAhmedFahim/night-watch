"""Replay Night 0 and every night in harness/nights/ against one base URL; one summary line per night.

    python harness/run_all.py <base_url> [--verbose] [--stagger-ms 50]

--verbose also prints every failing delivery's diff. Exit code 0 only if every night passes.
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import os
import sys

from replay import run

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NIGHTS = [os.path.join(ROOT, "docs", "Night_Watch_Night_0.json")] + \
    sorted(glob.glob(os.path.join(ROOT, "harness", "nights", "*.json")))


def short(f: dict) -> str:
    field = f["problems"][0].split(":")[0]
    return f"seq{f['seq']} {f['type']}({field})"


async def main_async(base_url: str, verbose: bool, stagger_ms: int) -> int:
    all_ok = True
    for path in NIGHTS:
        name = os.path.splitext(os.path.basename(path))[0]
        try:
            passed, total, failures = await run(base_url, path, stagger_ms, quiet=True)
        except Exception as e:  # unreachable server, bad file, ...
            print(f"ERROR {name:<28} {type(e).__name__}: {e}")
            all_ok = False
            continue
        ok = passed == total
        all_ok &= ok
        more = f", +{len(failures) - 6} more" if len(failures) > 6 else ""
        tail = "" if ok else "  failed: " + ", ".join(short(f) for f in failures[:6]) + more
        print(f"{'PASS' if ok else 'FAIL'}  {passed:>3}/{total:<3} {name:<28}{tail}")
        if verbose:
            for f in failures:
                print(f"        #{f['idx']} seq={f['seq']} {f['type']}")
                for p in f["problems"]:
                    print(f"            {p}")
    return 0 if all_ok else 1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--stagger-ms", type=int, default=50)
    a = ap.parse_args()
    sys.exit(asyncio.run(main_async(a.base_url, a.verbose, a.stagger_ms)))


if __name__ == "__main__":
    main()
