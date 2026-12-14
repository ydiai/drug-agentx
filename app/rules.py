"""確定性的白話規則：能否磨粉、服藥時機、禁忌。不交給 LLM 猜。"""
from __future__ import annotations

import re

from .knowledge import get_knowledge

NO_CRUSH_PATTERNS = [
    (r"長效|持續釋放|緩釋|控釋|延長釋放|\b(ER|SR|XR|XL|CR|MR|PR|LA|SA)\b|retard|depot|extended|sustained|controlled[- ]release|modified[- ]release",
     "緩釋/長效劑型，磨碎會讓藥物一次釋放，可能過量"),
    (r"腸溶|\b(EC|DR)\b|enteric|delayed[- ]release",
     "腸溶劑型，磨碎會被胃酸破壞或刺激胃"),
    (r"舌下|sublingual", "舌下錠，需含在舌下溶解，不是用吞的"),
    (r"軟膠囊|soft ?(gel|capsule)", "軟膠囊，不建議剪開或磨碎"),
]
SPECIAL_FORMS = [
    (r"口溶|口崩|速溶|\bODT\b|orally disintegrating", "ℹ️ 口溶/口崩錠：直接放在舌上溶解，不需要磨粉"),
    (r"發泡|泡騰|effervescent", "ℹ️ 發泡錠：請溶於水中服用，不需要磨粉"),
    (r"咀嚼|chewable", "ℹ️ 咀嚼錠：嚼碎服用，不需要磨粉"),
]
HAZARDOUS = ["methotrexate", "cyclophosphamide", "tamoxifen", "anastrozole", "letrozole",
             "finasteride", "dutasteride", "mycophenolate", "capecitabine", "imatinib"]


def crush_advice(drug: dict) -> tuple[str, str]:
    """回傳 (狀態, 白話說明)。狀態：no / caution / ok / not_needed / unknown。"""
    text = f"{drug.get('form','')} {drug.get('name_zh','')} {drug.get('name_en','')}"
    for pat, why in SPECIAL_FORMS:
        if re.search(pat, text, re.I):
            return "not_needed", why
    for pat, why in NO_CRUSH_PATTERNS:
        if re.search(pat, text, re.I):
            return "no", f"🚫 不可磨粉/剝半/嚼碎：{why}"
    ings = " ".join(drug.get("ingredient_list", []))
    if any(h in ings for h in HAZARDOUS):
        return "caution", "⚠️ 此類藥物磨粉會讓粉塵暴露給照顧者（孕婦尤其要避免接觸），請先問藥師"
    form = drug.get("form", "")
    if "膠囊" in form or "capsule" in form.lower():
        return "caution", "⚠️ 膠囊通常不磨；部分膠囊可打開倒出粉末，但需確認成分，請先問藥師"
    if re.search(r"錠|tablet", form + drug.get("name_zh", ""), re.I):
        return "ok", "✅ 一般速效錠劑多半可磨粉，但仍請先和藥師確認（部分藥物磨粉後會苦或影響藥效）"
    if form:
        return "not_needed", f"ℹ️ 劑型為「{form}」，不屬於需要磨粉的錠劑"
    return "unknown", "❔ 資料庫沒有劑型資訊，磨粉前請務必先問藥師"


def meal_advice(drug: dict) -> str:
    kn = get_knowledge()
    n = kn.note_for(drug.get("ingredient_list", []))
    usage = drug.get("usage", "") or ""
    hint = ""
    for kw in ("飯前", "飯後", "空腹", "隨餐", "睡前", "飯間"):
        if kw in usage:
            hint = f"（許可證用法欄位提及「{kw}」）"
            break
    if n:
        return n["timing"] + hint
    return (hint + " " if hint else "") + "資料庫沒有明確記載，請依藥袋標示或詢問藥師"


def caution_notes(drug: dict) -> str:
    n = get_knowledge().note_for(drug.get("ingredient_list", []))
    return n["caution"] if n else "完整禁忌請查閱藥品仿單或詢問藥師"
