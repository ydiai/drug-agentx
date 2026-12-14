"""把結果排成白話訊息。style='line'（純文字）或 'slack'（mrkdwn）。"""
from __future__ import annotations

from .compare import CompareResult
from .rules import caution_notes, crush_advice, meal_advice

DISCLAIMER = "※ 本資訊僅供參考，不能取代醫師或藥師的專業判斷；用藥前請依醫囑與藥袋標示，有疑問請諮詢藥師。"
SEV_ICON = {"禁忌": "⛔", "嚴重": "🔴", "中度": "🟠", "注意": "🟡", "重複": "🔁"}


def _b(text: str, style: str) -> str:
    return f"*{text}*" if style == "slack" else f"【{text}】"


def drug_card(drug: dict, style: str = "line") -> str:
    status, crush = crush_advice(drug)
    kind = "（以成分查詢，非特定廠牌）" if drug.get("virtual") else ""
    otc = ""
    if drug.get("category"):
        otc = f"（{'非處方' if drug.get('otc') else '需醫師處方/指示'}）"
    ind = (drug.get("indication") or "").replace("\n", " ")
    if len(ind) > 120:
        ind = ind[:120] + "…"
    lines = [
        f"💊 {_b(drug.get('name_zh') or drug.get('name_en'), style)}{kind}",
        f"成分：{', '.join(drug.get('ingredient_list') or []) or '資料庫未載明'}",
    ]
    if drug.get("license_no"):
        lines.append(f"許可證：{drug['license_no']} {otc}".strip())
    if ind:
        lines.append(f"用途：{ind}")
    lines += [
        f"🍚 吃的時機：{meal_advice(drug)}",
        f"🔨 能不能磨粉：{crush}",
        f"⚠️ 禁忌/注意：{caution_notes(drug)}",
    ]
    return "\n".join(lines)


def compare_text(res: CompareResult, style: str = "line") -> str:
    head = f"🔎 已比對 {len(res.names)} 項：{'、'.join(res.names)}"
    if res.unresolved:
        head += f"\n❓ 找不到：{'、'.join(res.unresolved)}（請換個寫法，或拍藥袋/藥盒照片）"
    if not res.findings:
        body = "✅ 在內建規則中沒有發現重複用藥或已知的重大交互作用。\n（規則庫並非涵蓋所有藥物，這不代表絕對安全，請讓藥師再確認。）"
    else:
        blocks = []
        for f in res.findings:
            icon = SEV_ICON.get(f.severity, "•")
            blocks.append(f"{icon} {_b(f.severity, style)} {f.title}\n{f.detail}" + (f"\n👉 {f.advice}" if f.advice else ""))
        body = "\n\n".join(blocks)
    return f"{head}\n\n{body}\n\n{DISCLAIMER}"


def split_for_line(text: str, size: int = 4800) -> list[str]:
    out, cur = [], ""
    for para in text.split("\n\n"):
        if len(cur) + len(para) + 2 > size and cur:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        out.append(cur)
    return out[:5]
