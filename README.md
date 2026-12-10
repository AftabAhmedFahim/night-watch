# Night Watch

A real-time fraud rule engine behind an HTTP API, built for the RUET CSE Fest 2K27 Byte City AI Hackathon (Mission 01).
`POST /decide` takes one banking event and returns its decision. It puts each night's events back in order, keeps
balances, holds and freezes, and applies the live fraud rules, which arrive in plain English and are compiled into
exact conditions by an LLM.

## Setup and run

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt     # Linux/mac: .venv/bin/pip
cp .env.example .env                                   # fill in the variables below
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1
```

Always run **exactly one worker**: all state lives in memory per `session_id`.

| Env var | Meaning |
|---|---|
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Primary rule compiler: Gemini Flash, free tier |
| `GROQ_API_KEY`, `GROQ_MODEL` | Fallback on 429/timeout: Groq, free tier (OpenAI-compatible API) |
| `PORT` | HTTP port (default 8000) |

Docker: `docker build -t night-watch . && docker run -p 8000:8000 --env-file .env night-watch`

## Test

```bash
pytest -q                                                                         # unit tests
python harness/replay.py http://127.0.0.1:8000 docs/Night_Watch_Night_0.json      # practice night, field-by-field diff
for f in harness/nights/*.json; do python harness/replay.py http://127.0.0.1:8000 "$f"; done   # our edge-case nights
python harness/replay.py http://127.0.0.1:8000 harness/nights/E5-rush.json --stagger-ms 0       # 30 concurrent requests
```

`python harness/run_all.py <base_url> [--verbose]` replays Night 0 and every file in `harness/nights/` and prints one line per night.

`harness/nights/` holds hand-worked nights in the Night 0 format: ledger and holds (E1), duplicates, 400 then resend,
payload mismatch, a gap and a stale copy (E2), freeze (E3), a FRAUD verdict marking a payee (E4), and a 30-request rush on one
account (E5).

## Deploy

- **Render** web service, Singapore region, built from the `Dockerfile`, free instance. Health check path: `/health`.
- **Single worker** (`--workers 1` in the Dockerfile `CMD`). All state is in memory, so never scale above one instance or worker.
- **Auto-deploy on every push to `main`** during the build window. Check the live URL with `python harness/run_all.py https://<service>.onrender.com`.
- API keys (`GEMINI_*`, `GROQ_*`) are set in Render's environment, never in the repo.
- **At submission: turn auto-deploy OFF** in Render, and record the deployed commit hash. The service must not change after 10:00 PM
  and must stay up through the evaluation window.
- The free instance sleeps when idle, and a restart wipes in-memory nights. Keep an external pinger on `/health` running during evaluation.

## Architecture

```
POST /decide ─► main.py ─► validation.py ─► sequencer.py ─► pipeline.py ─┬─► rules/compiler.py ─► rules/llm.py (Gemini → Groq)
  JSON parse     400s        per-session order,     steps 1–7 of     │      (SESSION_START / RULES_UPDATE)
                             duplicates, 409s,      PS §10.2         └─► rules/evaluator.py ─► facts.py ─► features.py
                             1500 ms gap timer      + ledger.py           (money-out events)
```

- **Validation** returns the PS §8.4 400 errors. Invalid events change nothing and don't take their seq's turn.
- **Sequencer** processes each night strictly in seq order. It buffers early events, gives up a missing seq after
  `gap_timeout_ms`, replays stored answers to duplicates, and returns 409 for mismatches and stale copies.
- **Pipeline** runs money in → frozen → funds → rules → hold capacity → freeze → apply. It also handles analyst verdicts and ruleset
  updates (a 422 on compile failure).
- **Ledger** tracks available balances, open holds (incl. INTERNAL receivers), HOLDs per Dhaka-clock hour, frozen accounts,
  and confirmed-fraud payees.
- **Compiler**: outcome words are parsed by regex. Conditions come from one LLM call per ruleset (Gemini, falling back to Groq),
  are checked by a validator, and are cached by exact text. Explanations come from a template, never the LLM.
- **Evaluator** applies strict-typed operators and missing-fact semantics, orders rules by (priority, id), honours stop, and collects facts.

Team docs: `CLAUDE.md` (rules and traps), `PRD.md` (requirements), `plan.md` (work split), `review.md` (checklists).

## AI tools used

- **Claude Code** (Anthropic, Claude Opus) with the `karpathy-guidelines` and `ponytail` plugins: scaffolding, docs,
  pipeline/ledger code and tests. _(Person D)_
- _Person A: TBD_
- _Person B: TBD_
- _Person C: TBD_
- **Runtime LLMs:** Google Gemini Flash (free tier) and Groq (free tier) compile rule text into conditions.

## Open-source libraries and credits

- [FastAPI](https://fastapi.tiangolo.com/) (MIT), with [Starlette](https://www.starlette.io/) (BSD-3) and [Pydantic](https://docs.pydantic.dev/) (MIT)
- [Uvicorn](https://www.uvicorn.org/) (BSD-3)
- [HTTPX](https://www.python-httpx.org/) (BSD-3)
- [python-dotenv](https://github.com/theskumar/python-dotenv) (BSD-3)
- [pytest](https://pytest.org/) (MIT)
