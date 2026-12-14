from __future__ import annotations

import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from urllib.parse import parse_qsl

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from pydantic import BaseModel

from .agent import Assistant
from .channels import line, slack
from .config import get_settings
from .db import DrugDB

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    if not s.db_path.exists():
        logging.getLogger("drug-agent").warning("找不到 %s，請先執行 python -m app.ingest", s.db_path)
    db = DrugDB(s.db_path)
    state["assistant"] = Assistant(db)
    state["db"] = db
    yield


app = FastAPI(title="藥品大全 AI Agent", lifespan=lifespan)


@app.get("/healthz")
def healthz():
    return {"ok": True, "drugs": state["db"].count()}


class Query(BaseModel):
    user_id: str = "web"
    text: str


@app.post("/api/query")
def api_query(q: Query, request: Request):
    """通用 HTTP 介面（需設定 API_TOKEN，並以 Authorization: Bearer 帶入），避免被人白嫖 LLM 額度。"""
    token = os.environ.get("API_TOKEN", "")
    got = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not token or not hmac.compare_digest(got, token):
        raise HTTPException(401, "unauthorized")
    return {"reply": state["assistant"].handle_text(q.user_id, q.text, "line")}


@app.post("/line/webhook")
async def line_webhook(request: Request, bg: BackgroundTasks):
    body = await request.body()
    if not line.verify_signature(body, request.headers.get("x-line-signature", ""), get_settings().line_channel_secret):
        raise HTTPException(401, "bad signature")
    for ev in json.loads(body).get("events", []):
        bg.add_task(line.process_event, state["assistant"], ev)
    return {"ok": True}


@app.post("/slack/events")
async def slack_events(request: Request, bg: BackgroundTasks):
    body = await request.body()
    h = request.headers
    if not slack.verify_signature(body, h.get("x-slack-request-timestamp", ""), h.get("x-slack-signature", ""),
                                  get_settings().slack_signing_secret):
        raise HTTPException(401, "bad signature")
    payload = json.loads(body)
    if payload.get("type") == "url_verification":
        return {"challenge": payload["challenge"]}
    if h.get("x-slack-retry-num") or slack.is_duplicate(payload.get("event_id", "")):
        return {"ok": True}
    ev = payload.get("event", {})
    if ev.get("type") in ("app_mention", "message"):
        bg.add_task(slack.process_event, state["assistant"], ev)
    return {"ok": True}


@app.post("/slack/command")
async def slack_command(request: Request, bg: BackgroundTasks):
    body = await request.body()
    h = request.headers
    if not slack.verify_signature(body, h.get("x-slack-request-timestamp", ""), h.get("x-slack-signature", ""),
                                  get_settings().slack_signing_secret):
        raise HTTPException(401, "bad signature")
    form = dict(parse_qsl(body.decode()))
    bg.add_task(slack.process_command, state["assistant"], form)
    return {"response_type": "ephemeral", "text": "🔎 查詢中…"}
