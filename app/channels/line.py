"""LINE Messaging API webhook。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging

import httpx

from ..agent import Assistant
from ..cards import split_for_line
from ..config import get_settings

log = logging.getLogger("drug-agent.line")
API = "https://api.line.me/v2/bot"
DATA_API = "https://api-data.line.me/v2/bot"


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    if not secret or not signature:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature)


def _headers() -> dict:
    return {"Authorization": f"Bearer {get_settings().line_channel_token}"}


def _send(reply_token: str, user_id: str, text: str) -> None:
    msgs = [{"type": "text", "text": t} for t in split_for_line(text)]
    with httpx.Client(timeout=15) as c:
        r = c.post(f"{API}/message/reply", headers=_headers(), json={"replyToken": reply_token, "messages": msgs})
        if r.status_code != 200 and user_id:  # replyToken 過期時改用 push
            log.warning("reply failed %s, fallback to push", r.status_code)
            c.post(f"{API}/message/push", headers=_headers(), json={"to": user_id, "messages": msgs})


def _loading(user_id: str) -> None:
    try:
        httpx.post(f"{API}/chat/loading/start", headers=_headers(), json={"chatId": user_id, "loadingSeconds": 20}, timeout=5)
    except Exception:
        pass


def process_event(assistant: Assistant, event: dict) -> None:
    if event.get("type") != "message":
        return
    src = event.get("source", {})
    uid = src.get("userId", "")
    token = event.get("replyToken", "")
    msg = event.get("message", {})
    try:
        _loading(uid)
        if msg.get("type") == "text":
            out = assistant.handle_text(uid, msg.get("text", ""), "line")
        elif msg.get("type") == "image":
            r = httpx.get(f"{DATA_API}/message/{msg['id']}/content", headers=_headers(), timeout=30)
            r.raise_for_status()
            out = assistant.handle_image(uid, r.content, "line")
        else:
            out = "目前支援文字訊息與藥袋/藥盒照片喔。"
    except Exception:
        log.exception("line event failed")  # 不記錄使用者內容，避免洩漏健康資訊
        out = "抱歉，處理時發生問題，請稍後再試一次。"
    _send(token, uid, out)
