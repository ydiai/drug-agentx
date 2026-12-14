"""Slack Events API + Slash command（/drug）。"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time

import httpx

from ..agent import Assistant
from ..config import get_settings

log = logging.getLogger("drug-agent.slack")
_seen: dict[str, float] = {}


def verify_signature(body: bytes, timestamp: str, signature: str, secret: str, now: float | None = None) -> bool:
    if not (secret and timestamp and signature):
        return False
    try:
        if abs((now or time.time()) - int(timestamp)) > 300:
            return False
    except ValueError:
        return False
    base = f"v0:{timestamp}:".encode() + body
    expected = "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def is_duplicate(event_id: str) -> bool:
    now = time.time()
    for k in [k for k, t in _seen.items() if now - t > 600]:
        del _seen[k]
    if not event_id or event_id in _seen:
        return bool(event_id)
    _seen[event_id] = now
    return False


def _post(channel: str, text: str, thread_ts: str | None) -> None:
    httpx.post("https://slack.com/api/chat.postMessage",
               headers={"Authorization": f"Bearer {get_settings().slack_bot_token}"},
               json={"channel": channel, "text": text, "thread_ts": thread_ts, "mrkdwn": True}, timeout=15)


def process_event(assistant: Assistant, event: dict) -> None:
    if event.get("bot_id") or event.get("subtype") not in (None, "file_share"):
        return
    etype = event.get("type")
    if etype == "message" and event.get("channel_type") != "im":
        return  # 頻道內只回應 @mention
    uid = event.get("user", "")
    channel = event.get("channel", "")
    thread = event.get("thread_ts") or event.get("ts")
    text = re.sub(r"<@[A-Z0-9]+>", "", event.get("text", "")).strip()
    try:
        images = [f for f in event.get("files", []) if str(f.get("mimetype", "")).startswith("image/")]
        if images:
            r = httpx.get(images[0]["url_private_download"], timeout=30, follow_redirects=True,
                          headers={"Authorization": f"Bearer {get_settings().slack_bot_token}"})
            r.raise_for_status()
            out = assistant.handle_image(uid, r.content, "slack")
        elif text:
            out = assistant.handle_text(uid, text, "slack")
        else:
            return
    except Exception:
        log.exception("slack event failed")
        out = "抱歉，處理時發生問題，請稍後再試一次。"
    _post(channel, out, thread)


def process_command(assistant: Assistant, form: dict) -> None:
    uid, text, url = form.get("user_id", ""), form.get("text", ""), form.get("response_url", "")
    try:
        out = assistant.handle_text(uid, text, "slack") if text.strip() else \
            "用法：`/drug 藥名1, 藥名2, ...` 比對多種藥；`/drug 喉嚨痛又咳嗽` 以症狀找藥；`/drug 阿斯匹靈 怎麼吃`"
    except Exception:
        log.exception("slack command failed")
        out = "抱歉，處理時發生問題，請稍後再試一次。"
    # ephemeral：只有提問者看得到，避免健康資訊曝光在公開頻道
    httpx.post(url, json={"response_type": "ephemeral", "text": out}, timeout=15)
