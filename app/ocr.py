"""藥袋/藥盒/處方箋 OCR：用 Claude 視覺讀出藥名，再回資料庫比對。

注意：這裡只讀「文字」。不做藥丸外觀（顏色/刻字）辨識，因為可靠度不足、辨錯有風險。
"""
from __future__ import annotations

import base64
import json
import re

import anthropic

from .config import get_settings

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
        return json.loads(m.group(0))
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
    client = anthropic.Anthropic(api_key=s.anthropic_api_key)
    msg = client.messages.create(
        model=s.ocr_model,
        max_tokens=1500,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": sniff_media_type(image_bytes),
                                         "data": base64.b64encode(image_bytes).decode()}},
            {"type": "text", "text": OCR_PROMPT},
        ]}],
    )
    text = "".join(b.text for b in msg.content if b.type == "text")
    return _extract_json(text)
