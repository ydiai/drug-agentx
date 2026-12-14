"""SQLite 藥品資料庫：名稱模糊查詢、適應症（症狀）反查。"""
from __future__ import annotations

import difflib
import re
import sqlite3
from pathlib import Path

from .knowledge import extract_ingredients, get_knowledge

SCHEMA = """
CREATE TABLE IF NOT EXISTS drugs (
  id INTEGER PRIMARY KEY,
  license_no TEXT UNIQUE,
  name_zh TEXT, name_en TEXT, indication TEXT, form TEXT,
  category TEXT, controlled TEXT, ingredients TEXT, usage TEXT,
  maker TEXT, applicant TEXT
);
CREATE INDEX IF NOT EXISTS idx_name_zh ON drugs(name_zh);
CREATE INDEX IF NOT EXISTS idx_name_en ON drugs(name_en);
"""

OTC_MARKERS = ("成藥", "指示藥")  # 乙類成藥、甲類成藥、醫師藥師藥劑生指示藥品
RX_MARKERS = ("須由醫師", "處方")


def _clean(q: str) -> str:
    return re.sub(r"[%_]", "", q.strip())


def is_otc(category: str | None) -> bool:
    c = category or ""
    return any(m in c for m in OTC_MARKERS) and not any(m in c for m in RX_MARKERS)


class DrugDB:
    def __init__(self, path: str | Path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._names: list[str] | None = None
        self._resolve_cache: dict[tuple[str, bool], dict | None] = {}

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM drugs").fetchone()[0]

    # ---------- 名稱查詢 ----------
    def search_name(self, q: str, limit: int = 6) -> list[dict]:
        q = _clean(q)
        if not q:
            return []
        ql = q.lower()
        rows = self.conn.execute(
            """SELECT * FROM (
                 SELECT *, CASE
                   WHEN name_zh = :q OR lower(name_en) = :ql OR license_no = :q THEN 0
                   WHEN name_zh LIKE :q || '%' OR lower(name_en) LIKE :ql || '%' THEN 1
                   WHEN name_zh LIKE '%' || :q || '%' OR lower(name_en) LIKE '%' || :ql || '%' THEN 2
                   WHEN lower(ingredients) LIKE '%' || :ql || '%' THEN 3
                   ELSE 9 END AS rank FROM drugs)
               WHERE rank < 9 ORDER BY rank, length(name_zh) LIMIT :n""",
            {"q": q, "ql": ql, "n": limit},
        ).fetchall()
        return [self._row(r) for r in rows]

    def fuzzy_names(self, q: str, n: int = 5) -> list[dict]:
        if not q or n <= 0:
            return []
        if self._names is None:
            self._names = [r[0] for r in self.conn.execute("SELECT DISTINCT name_zh FROM drugs WHERE name_zh != ''")]
        hits = difflib.get_close_matches(q, self._names, n=n, cutoff=0.6)
        if not hits:
            return []
        placeholders = ",".join("?" for _ in hits)
        rows = self.conn.execute(
            f"SELECT * FROM drugs WHERE name_zh IN ({placeholders})",
            hits,
        ).fetchall()
        by_name: dict[str, dict] = {}
        for r in rows:
            row_dict = self._row(r)
            name = row_dict.get("name_zh") or ""
            if name and name not in by_name:
                by_name[name] = row_dict
        return [by_name[h] for h in hits if h in by_name]

    def get(self, license_no: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM drugs WHERE license_no = ?", (license_no,)).fetchone()
        return self._row(r) if r else None

    def resolve(self, text: str, fuzzy: bool = True) -> dict | None:
        """把使用者輸入（品名/學名/俗稱/證號）解析成一筆藥品；找不到產品但是已知成分時回傳「虛擬藥品」。"""
        key = text.strip()
        if not key:
            return None
        cache_key = (key, fuzzy)
        if cache_key in self._resolve_cache:
            return self._resolve_cache[cache_key]

        kn = get_knowledge()
        ing = kn.alias_ingredient(key)
        hits = self.search_name(key, limit=3)
        result: dict | None = None
        if hits and hits[0]["rank"] <= 2:
            result = hits[0]
        elif ing:
            result = {
                "license_no": "", "name_zh": key, "name_en": ing, "indication": "", "form": "",
                "category": "", "ingredients": ing, "ingredient_list": [ing], "usage": "",
                "virtual": True, "rank": 3,
            }
        elif hits:
            result = hits[0]
        elif fuzzy:
            fz = self.fuzzy_names(key, n=1)
            result = fz[0] if fz else None

        self._resolve_cache[cache_key] = result
        return result

    # ---------- 症狀反查 ----------
    def search_indication(self, terms: list[str], limit: int = 12, otc_first: bool = True) -> list[dict]:
        terms = [_clean(t) for t in terms if _clean(t)]
        if not terms:
            return []
        score = " + ".join(f"(indication LIKE '%' || :t{i} || '%')" for i in range(len(terms)))
        params = {f"t{i}": t for i, t in enumerate(terms)}
        params["n"] = limit * 8
        rows = self.conn.execute(
            f"SELECT *, ({score}) AS hits FROM drugs WHERE hits > 0 ORDER BY hits DESC, length(indication) LIMIT :n",
            params,
        ).fetchall()
        items = [self._row(r) | {"hits": r["hits"]} for r in rows]
        items.sort(key=lambda d: (-d["hits"], 0 if (otc_first and is_otc(d["category"])) else 1, len(d["indication"])))
        seen: set[str] = set()
        out: list[dict] = []
        for d in items:  # 同名只留一筆
            key = d["name_zh"]
            if key in seen:
                continue
            seen.add(key)
            out.append(d)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["ingredient_list"] = extract_ingredients(d.get("ingredients"))
        d["otc"] = is_otc(d.get("category"))
        return d
