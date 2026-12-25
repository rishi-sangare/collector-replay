"""The agent's HTTP side: one WebSocket per call, and the call's trace for the grader.

    uv run uvicorn agent.server:app --host 127.0.0.1 --port 18110
"""
import uuid

from fastapi import FastAPI, HTTPException, WebSocket

from agent import bot
from agent.config import get_settings

app = FastAPI(title="collector-replay agent")


@app.get("/health")
async def health():
    s = get_settings()
    return {"ok": True, "llm": s.llm_model, "tts": s.tts}


@app.websocket("/call")
async def call(websocket: WebSocket, account: str, call_id: str | None = None):
    await websocket.accept()
    await bot.run_call(websocket, call_id or uuid.uuid4().hex[:12], account)


@app.get("/trace/{call_id}")
async def trace(call_id: str):
    t = bot.trace_json(call_id)
    if t is None:
        raise HTTPException(404, "no such call")
    return t
