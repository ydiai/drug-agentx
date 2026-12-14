"""對話入口：指令 → 快速比對 → Groq tool-use Agent。圖片 → OCR → 自動比對。"""
from __future__ import annotations

import json
import logging

from groq import Groq

from .cards import DISCLAIMER, compare_text, drug_card
from .compare import CompareResult, analyze, split_names
from .config import get_settings
from .db import DrugDB
from .ocr import read_drug_image
from .store import store

log = logging.getLogger("drug-agent")

SYSTEM_PROMPT = """你是台灣的「藥品查詢小幫手」，對象是一般民眾與照顧者，使用繁體中文，語氣親切、白話、簡短。

# 工作方式
- 藥品事實（成分、劑型、許可證、適應症）一律透過工具查詢資料庫，不要憑記憶回答。工具查不到就誠實說查不到。
- 使用者用生活化描述症狀（例如「喉嚨卡卡一直咳」）時，先把它轉成標準的症狀/適應症關鍵詞（如「咳嗽」「喉嚨痛」「化痰」），呼叫 search_by_symptom；優先介紹非處方藥，並說明處方藥需醫師評估。
- 想知道某藥怎麼吃、能不能磨粉、禁忌 → 呼叫 get_drug_card，並把結果整理成「重點三句話」：何時吃、能不能磨粉、誰不能吃。
- 兩種以上的藥要比對 → 呼叫 compare_drugs（它是確定性規則比對，結果請照實轉述，不要刪減嚴重度）。
- 你不計算劑量，不開處方，不下診斷。劑量一律回答「依醫囑或藥袋標示」。

# 安全底線
- 出現胸痛、呼吸困難、意識不清、嚴重過敏（臉腫/喉嚨緊）、抽搐、大量出血、持續高燒、懷疑誤食或過量 → 先請對方立即就醫或撥 119，再談其他。
- 孩童、孕婦、哺乳、長期慢性病或腎肝功能不佳者 → 提醒務必先問醫師/藥師。
- 工具結果沒有的資訊不要編造；規則庫沒發現交互作用不等於安全，要說明。
- 每則回覆結尾不用重複長免責聲明（系統會自動附上），但遇到風險要明講。
"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_by_symptom",
            "description": (
                "用標準化的症狀/適應症關鍵詞反查藥品（資料來源：食藥署許可證的適應症欄位）。"
                "terms 請用 2-4 個簡短的中文醫學用語，例如 ['咳嗽','化痰','喉嚨痛']。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 5,
                    }
                },
                "required": ["terms"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_drug_card",
            "description": "查單一藥品的白話重點：成分、用途、飯前飯後、能否磨粉、禁忌。name 可為廠牌名、學名、俗稱或許可證字號。",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_drugs",
            "description": "一次比對 2~10 種藥，找出重複用藥與交互作用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 2,
                        "maxItems": 10,
                    }
                },
                "required": ["names"],
            },
        },
    },
]


def _sanitize_history(raw_history: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    for item in raw_history:
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and isinstance(content, str):
            cleaned.append({"role": role, "content": content})
    return cleaned


def _parse_tool_args(raw_args: str | None, fn_name: str) -> dict:
    try:
        parsed = json.loads(raw_args or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        log.warning("invalid tool arguments for %s: %s", fn_name, raw_args)
        return {}


class Assistant:
    def __init__(self, db: DrugDB):
        self.db = db

    # ------------ 工具實作 ------------
    def _resolve_all(self, names: list[str], fuzzy: bool = True) -> tuple[list[dict], list[str]]:
        found, missing = [], []
        for n in names[:10]:
            d = self.db.resolve(n, fuzzy=fuzzy)
            (found if d else missing).append(d or n)
        return found, missing

    def compare(self, names: list[str]) -> CompareResult:
        drugs, missing = self._resolve_all(names)
        res = analyze(drugs)
        res.unresolved = missing
        return res

    def run_tool(self, name: str, args: dict, style: str) -> str:
        if not isinstance(args, dict):
            args = {}
        if name == "search_by_symptom":
            terms = args.get("terms", [])
            if not isinstance(terms, list):
                terms = []
            rows = self.db.search_indication([str(t) for t in terms], limit=8)
            if not rows:
                return "資料庫中查無符合的藥品。請建議使用者描述得更具體，或直接就醫/詢問藥師。"
            return json.dumps(
                [
                    {
                        "name": r["name_zh"],
                        "ingredients": r["ingredient_list"],
                        "type": "非處方" if r["otc"] else "需醫師處方/指示",
                        "indication": (r["indication"] or "")[:100],
                        "form": r["form"],
                    }
                    for r in rows
                ],
                ensure_ascii=False,
            )
        if name == "get_drug_card":
            raw_name = args.get("name", "")
            d = self.db.resolve(str(raw_name)) if raw_name is not None else None
            return drug_card(d, style) if d else "查無此藥。可能是拼字不同，請使用者提供藥袋照片或完整名稱。"
        if name == "compare_drugs":
            raw_names = args.get("names", [])
            names = [str(x) for x in raw_names] if isinstance(raw_names, list) else []
            return compare_text(self.compare(names), style)
        return f"未知工具 {name}"

    # ------------ Agent 迴圈 ------------
    def ask_llm(self, uid: str, text: str, style: str) -> str:
        s = get_settings()
        client = Groq(api_key=s.groq_api_key)
        messages: list[dict] = (
            [{"role": "system", "content": SYSTEM_PROMPT}]
            + _sanitize_history(store.history(uid))
            + [{"role": "user", "content": text}]
        )
        reply = ""
        try:
            for _ in range(6):
                resp = client.chat.completions.create(
                    model=s.model,
                    max_tokens=1500,
                    messages=messages,
                    tools=TOOLS,
                    tool_choice="auto",
                )
                msg = resp.choices[0].message
                tool_calls = msg.tool_calls or []
                if not tool_calls:
                    reply = (msg.content or "").strip()
                    break

                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.content or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": tc.function.arguments,
                                },
                            }
                            for tc in tool_calls
                        ],
                    }
                )

                for tc in tool_calls:
                    fn_name = tc.function.name
                    args = _parse_tool_args(tc.function.arguments, fn_name)
                    try:
                        out = self.run_tool(fn_name, args, style)
                    except Exception:  # 工具錯誤不能讓整個對話掛掉
                        log.exception("tool %s failed", fn_name)
                        out = "工具執行失敗，請稍後再試。"
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": out,
                        }
                    )
        except Exception:
            log.exception("groq chat completion failed")
            return "抱歉，AI 服務目前忙碌或連線異常，請稍後再試一次。"

        reply = reply or "抱歉，我這次沒有整理出答案，請換個方式再問一次。"
        store.push(uid, "user", text)
        store.push(uid, "assistant", reply)
        return reply

    # ------------ 對外入口 ------------
    def handle_text(self, uid: str, text: str, style: str = "line") -> str:
        t = text.strip()
        if t in ("清除", "重設", "清除清單", "reset"):
            store.clear(uid)
            return "已清除你的藥品清單與對話紀錄。"
        if t in ("清單", "我的藥", "藥品清單"):
            b = store.basket(uid)
            return (
                ("目前清單：\n- " + "\n- ".join(b) + "\n\n輸入「比對」開始檢查，或繼續拍照/輸入加入藥品。")
                if b
                else "清單是空的。拍藥袋照片或輸入「加入 藥名」即可新增。"
            )
        if t.startswith(("加入", "+")):
            names = split_names(t.lstrip("加入+ ").strip())
            b = store.add(uid, names)
            return f"已加入，目前清單共 {len(b)} 項：{'、'.join(b)}\n輸入「比對」開始檢查。"
        if t in ("比對", "檢查", "檢查交互作用"):
            b = store.basket(uid)
            if len(b) < 2:
                return "清單裡至少需要 2 種藥。可以拍照、輸入「加入 藥名」，或直接用逗號列出多種藥。"
            return compare_text(self.compare(b), style)

        # 快速路徑：用逗號/頓號/換行列出 2 種以上，且每個都能解析 → 不經 LLM，秒回
        names = split_names(t)
        if len(names) >= 2 and all(len(n) <= 40 for n in names):
            drugs, missing = self._resolve_all(names, fuzzy=False)
            if not missing and len(drugs) >= 2:
                store.add(uid, names)
                return compare_text(self.compare(names), style)

        if not get_settings().groq_api_key:
            return "（系統尚未設定 GROQ_API_KEY，只能使用逗號列出藥名的比對功能）"
        return self.ask_llm(uid, t, style) + f"\n\n{DISCLAIMER}"

    def handle_image(self, uid: str, image: bytes, style: str = "line") -> str:
        ocr = read_drug_image(image)
        items = ocr.get("items", [])
        if not items:
            return f"這張照片我讀不出藥品資訊（{ocr.get('note') or '可能太模糊或沒拍到藥名'}）。請靠近、對焦、避免反光後重拍。"
        resolved, lines, names = [], [], []
        for it in items:
            key = it.get("license_no") or it.get("name") or ""
            d = self.db.resolve(key) or self.db.resolve(it.get("name", ""))
            label = it.get("name") or key
            if d:
                resolved.append(d)
                names.append(d["name_zh"] or label)
                lines.append(f"✔ {label} → {d['name_zh']}")
            else:
                lines.append(f"✖ {label}（資料庫查不到，請核對藥名）")
        head = "📷 辨識到的藥品（請核對是否正確，OCR 可能讀錯）：\n" + "\n".join(lines)
        if ocr.get("note"):
            head += f"\n⚠️ {ocr['note']}"
        if not resolved:
            return head
        store.add(uid, names)
        basket = store.basket(uid)
        if len(basket) >= 2:
            return head + "\n\n" + compare_text(self.compare(basket), style)
        return (
            head
            + "\n\n"
            + drug_card(resolved[0], style)
            + f"\n\n{DISCLAIMER}\n（再拍一張或輸入「加入 藥名」，我就能幫你比對重複用藥。）"
        )
