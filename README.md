# Night Watch

Night Watch is a real-time fraud rule engine built for Mission 01 of the Byte City AI Hackathon (RUET CSE Fest 2K27).
It exposes `GET /health` and `POST /decide`. For each banking event it applies the live fraud rules, which arrive in
plain English and are compiled into exact conditions. It keeps each night's bank state (balances, holds, freezes) and
returns one decision per event, even when events arrive out of order, duplicated, late or not at all.

## Live deployment

**Base URL: https://night-watch-iojw.onrender.com**

The service runs on Render (Singapore region) from the `Dockerfile` as a single worker on a free instance. An external
keep-alive pinger calls `/health` every 5 minutes so the instance never sleeps; a restart would wipe in-memory nights.

## Architecture

| Module | Role |
|---|---|
| `app/main.py` | FastAPI app: `GET /health`, `POST /decide`, JSON parsing, session lookup/creation |
| `app/validation.py` | Every PS §8.4 400 error (schema, types, strict timestamps, unknown session, unknown account) |
| `app/sequencer.py` | Per-session ordering, duplicate replay, gap timer, 409s, compile prewarm, session cleanup |
| `app/pipeline.py` | PS §10.2 steps 1–7, analyst verdicts, ruleset updates, response bodies and explanations |
| `app/ledger.py` | Available balances, open holds, HOLDs per Dhaka-clock hour, frozen accounts, confirmed-fraud payees |
| `app/features.py` | The `f.*` window features of the RL §2 keyword table |
| `app/facts.py` | Built-in facts (`account.*`, `txn.*`, `counterparty.*`) and `event.<path>` lookups |
| `app/rules/compiler.py` | English ruleset → compiled conditions: outcome regex, validator, alias map, caches |
| `app/rules/evaluator.py` | Strict-typed operators, missing-fact semantics, rule order, `stop`, facts collection |
| `app/rules/llm.py` | The only LLM call site: provider chain, rate tracker, time budget |
| `app/rules/prompt.py` | Compiler prompt: keyword table, RL §1.7 conventions, few-shot example |
| `app/types.py`, `app/session.py` | Shared types and the in-memory session store |

Request flow:

```
POST /decide ─► validation ─► sequencer ─► pipeline (PS §10.2 steps 1–7) ─► response
                  400s         order · duplicates ·    money in → frozen → funds → rules →
                               gap timeout · 409s      hold capacity → freeze → apply
```

- **Validation** rejects bad events with 400. A rejected event changes nothing and does not take its seq's turn.
- **Sequencer** processes each `session_id` strictly in seq order. It buffers early events, replays the stored response to a
  duplicate (409 `PAYLOAD_MISMATCH` if the payload differs), gives up every missing seq below the lowest buffered one
  after one `gap_timeout_ms` (1500 ms), and answers a late copy with 409 `STALE_SEQ`. When a `SESSION_START` or `RULES_UPDATE` arrives, its ruleset compile starts
  right away (prewarm), even if the event has to wait in the buffer.
- **Pipeline** runs PS §10.2: money in, frozen check, funds check, rules, hold capacity, freeze, apply.

All state is in memory per `session_id`. A session is freed 30 minutes after its `SESSION_END`, or after 2 hours with no
request at all (never while an event is pending or a gap timer runs).

## How the rules are compiled (the AI part)

- **Outcome** (decision, reason, freeze, stop) is parsed by regex from the fixed wording. The LLM never decides it.
- **Condition** comes from **one LLM call per ruleset** that covers every uncached rule text. The prompt holds the keyword
  table, the RL §1.7 wording conventions and a few-shot example. The reply is JSON only, at temperature 0.
- **Providers:** Groq `openai/gpt-oss-120b` and Gemini `gemini-3.5-flash` and `gemini-3-flash-preview`. A per-provider
  rate tracker counts requests and tokens per minute; the fastest model with free-tier headroom goes first, and the chain
  moves on after a 429, a timeout or an error. The whole compile has a **6 s budget**.
- **Validator:** every fact must be a keyword-table name or a valid `event.<path>`; ops and value types must fit; nesting
  depth is limited; every number and quoted string in the text must appear in the output (and no extra numbers). Rules
  that fail are retried once, with the errors sent back to the model.
- **Alias map:** irregular feature names (`f.out_cnt_60m`, `f.failed_25m`, `f.out_sum_30m_inc`, `f.payers_60m`, ...) are
  mapped by meaning, and a window with no keyword becomes `undefined:` (always missing). A missing `event.` prefix is added
  automatically.
- **Caches** are keyed by exact text, per ruleset and per rule, and concurrent compiles share in-flight work. Failed compiles
  are not cached. 422 `COMPILATION_FAILED` is returned only when everything fails.
- Explanations come from a template, never from the LLM.

## Setup and run

Python 3.12. Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt          # add -r requirements-dev.txt for tests
Copy-Item .env.example .env                              # then fill in the values
.venv\Scripts\uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

bash (Linux/macOS):

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt               # add -r requirements-dev.txt for tests
cp .env.example .env                                     # then fill in the values
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Variables in `.env` (names only; never commit `.env`):

- `GEMINI_API_KEY`, `GEMINI_MODEL` (may be a comma-separated list)
- `GROQ_API_KEY`, `GROQ_MODEL`
- `MISTRAL_API_KEY`, `MISTRAL_MODEL`: optional, currently disabled in `app/rules/llm.py`

**Always run a single worker.** Each night's ledger, holds, sequencer buffer and stored responses live in process
memory, so a second worker would see a different, empty state for the same `session_id`.

Docker: `docker build -t night-watch . && docker run -p 8000:8000 --env-file .env night-watch`

## Testing

```bash
pytest -q
```

The LLM is mocked in unit tests; real calls are blocked under pytest. Live compiler tests run only with
`NIGHTWATCH_LIVE_LLM=1`.

Harness (against a running server, local or live):

```bash
python harness/run_all.py <base_url> [--verbose]                    # Night 0 + harness/nights/E1–E5, one line per night
python harness/replay.py <base_url> <night.json> [--stagger-ms 0]   # one night, field-by-field diff
```

`replay.py` gives each run a fresh `session_id` and compares status, decision, reason codes, matched rules, actions,
`balance_after` and every fact with strict JSON types. The hand-worked nights in `harness/nights/`:

| Night | Covers |
|---|---|
| E1-ledger-holds | Balances, HOLDs, hourly hold capacity, analyst verdicts (LEGIT, FRAUD, repeated, on a non-HOLD), insufficient funds, money in |
| E2-delivery | Duplicates, 409 `PAYLOAD_MISMATCH`, a 400 then a valid resend, a gap given up, 409 `STALE_SEQ`, unknown session |
| E3-freeze | A freezing DECLINE, later debits declined as frozen, money in still credited, a `RULES_UPDATE` |
| E4-confirmed-fraud | A FRAUD verdict on an approved transfer marks its payee, so a later transfer to it sees `counterparty.confirmed_fraud` |
| E5-rush | 30 transfers on one account sent concurrently (`--stagger-ms 0`), still processed in seq order |

## Assumptions (where the spec is silent)

- When several rules match, the most severe decision wins (DECLINE > HOLD > APPROVE). `reason_codes` are the matched
  rules' reasons in evaluation order, deduplicated, with `NONE` removed (`["NONE"]` if nothing is left). The ruleset
  default applies only when no rule matched.
- Duplicate payloads are compared without `received_at`.
- Sessions are freed 30 minutes after `SESSION_END`, or after 2 hours idle.
- When the gap timer fires, every missing seq below the lowest buffered seq is given up at once, so consecutive
  drops cost one gap timeout, not one each.
- Any internal evaluator error falls back to the ruleset default and is logged, instead of returning a 500.

## AI tools used

- **Claude Code** (Anthropic), with the Karpathy guidelines, Ponytail and taste skills, used by Aftab.
- **OpenAI Codex**, used by the other teammates for code generation and review.
- **Runtime LLMs** that compile the English rules: Gemini (`gemini-3.5-flash`, `gemini-3-flash-preview`) and Groq
  (`openai/gpt-oss-120b`), free tiers only.

All code was written during the contest window, and every member reviewed it and can explain it.

## Open-source credits

- [FastAPI](https://fastapi.tiangolo.com/) (MIT), with [Starlette](https://www.starlette.io/) (BSD-3) and [Pydantic](https://docs.pydantic.dev/) (MIT)
- [Uvicorn](https://www.uvicorn.org/) (BSD-3)
- [HTTPX](https://www.python-httpx.org/) (BSD-3)
- [python-dotenv](https://github.com/theskumar/python-dotenv) (BSD-3)
- [pytest](https://pytest.org/) (MIT)

## Team

Team: Touch_Grass