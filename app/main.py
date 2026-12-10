"""HTTP entry point (PS §5). Owner: Person D.

Run: uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1
"""
from __future__ import annotations

import json

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

load_dotenv()

from app.sequencer import submit  # noqa: E402
from app.session import store  # noqa: E402
from app.types import Event, error_body  # noqa: E402
from app.validation import validate  # noqa: E402

app = FastAPI()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(error_body("MALFORMED_JSON"), status_code=400)
    if not isinstance(body, dict):
        return JSONResponse(error_body("MALFORMED_JSON"), status_code=400)

    err = validate(body, store)
    if err:
        status, code = err
        return JSONResponse(error_body(code), status_code=status)

    session = store.get(body["session_id"])
    if session is None:  # validation guarantees this is a SESSION_START
        session = store.create(body["session_id"])

    status, out = await submit(session, Event.from_body(body))
    return JSONResponse(out, status_code=status)
