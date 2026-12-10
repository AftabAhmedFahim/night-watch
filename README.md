# Night Watch

A real-time fraud rule engine behind an HTTP API, built for the RUET CSE Fest 2K27 Byte City AI Hackathon (Mission 01).
`POST /decide` takes one banking event and returns its decision. It puts the night's events back in order, keeps
balances, holds and freezes, and applies the live fraud rules, which arrive in plain English and are compiled with an LLM.

## Setup

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt     # Linux/mac: .venv/bin/pip
cp .env.example .env                                   # set LLM_PROVIDER, LLM_MODEL, LLM_API_KEY
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

- Tests: `pytest -q`
- Replay a night and diff every response: `python harness/replay.py http://127.0.0.1:8000 docs/Night_Watch_Night_0.json`
- Docker: `docker build -t night-watch . && docker run -p 8000:8000 --env-file .env night-watch`

Always run **one worker**: all state is in memory per session.

## Tech stack

Python 3.11+, FastAPI, Uvicorn, httpx, python-dotenv; pytest for tests. LLM: _TBD (provider/model set via env)_.

## Layout

See `CLAUDE.md` (module map and traps), `PRD.md` (requirements), `plan.md` (work split), `review.md` (checklists).

## AI tools used

- Claude Code (Anthropic) for scaffolding, docs and code assistance
- _TBD: the LLM used at runtime to compile rule text into conditions_
- _TBD: other assistants used by team members_

## Credits

FastAPI, Starlette, Pydantic, Uvicorn, httpx, python-dotenv, pytest. All are open source under their respective licenses.
