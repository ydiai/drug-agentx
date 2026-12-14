"""藥袋/藥盒/處方箋 OCR：用 Groq 視覺模型讀出藥名，再回資料庫比對。

注意：這裡只讀「文字」。不做藥丸外觀（顏色/刻字）辨識，因為可靠度不足、辨錯有風險。
"""
from __future__ import annotations

import base64
import json
import logging
import re

from groq import Groq

from .config import get_settings

log = logging.getLogger("drug-agent.ocr")

OCR_PROMPT = """這是藥袋、藥盒、仿單或處方箋的照片。請只擷取照片上「清楚可見」的藥品資訊，不要猜測。
輸出純 JSON（不要 markdown、不要解釋）：
{"items":[{"name":"藥名(原文)","strength":"含量或規格，沒有就空字串","license_no":"許可證字號，沒有就空字串","usage_text":"藥袋上的用法文字，沒有就空字串"}],
 "legible": true或false, "note":"若模糊、反光、被遮住請簡短說明，否則空字串"}
一張照片可能有多種藥，請全部列出；看不清楚的藥不要硬猜。"""


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"items": [], "legible": False, "note": "無法解析辨識結果"}
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else {"items": [], "legible": False, "note": "無法解析辨識結果"}
    except json.JSONDecodeError:
        return {"items": [], "legible": False, "note": "無法解析辨識結果"}


def sniff_media_type(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def read_drug_image(image_bytes: bytes) -> dict:
    s = get_settings()
    if not s.groq_api_key:
        return {"items": [], "legible": False, "note": "尚未設定 GROQ_API_KEY"}

    media_type = sniff_media_type(image_bytes)
    b64_data = base64.b64encode(image_bytes).decode()
    client = Groq(api_key=s.groq_api_key)

    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{media_type};base64,{b64_data}",
                    },
                },
                {"type": "text", "text": OCR_PROMPT},
            ],
        }
    ]

    try:
        try:
            resp = client.chat.completions.create(
                model=s.ocr_model,
                max_tokens=1500,
                messages=messages,
                response_format={"type": "json_object"},
            )
        except Exception:
            resp = client.chat.completions.create(
                model=s.ocr_model,
                max_tokens=1500,
                messages=messages,
            )
    except Exception:
        log.exception("groq vision ocr failed")
        return {"items": [], "legible": False, "note": "影像辨識服務暫時無法使用"}

    content = resp.choices[0].message.content if resp.choices else ""
    if isinstance(content, list):
        text = "".join(
            part.get("text", "") if isinstance(part, dict) else getattr(part, "text", "")
            for part in content
        )
    else:
        text = content or ""

    return _extract_json(text)
