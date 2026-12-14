"""成分正規化、藥理分類、交互作用規則與白話備註（皆為可審閱的 CSV，非黑箱）。"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache

from .config import get_settings

SALT_WORDS = {
    "hydrochloride", "hcl", "besylate", "maleate", "sulfate", "sulphate", "succinate",
    "tartrate", "mesylate", "fumarate", "bromide", "hydrobromide", "dihydrate",
    "monohydrate", "anhydrous", "phosphate", "acetate", "sodium", "potassium",
    "calcium", "magnesium", "hemihydrate", "trihydrate", "citrate", "nitrate",
}
_UNIT = r"(?:mg|g|mcg|μg|ug|iu|ml|%|meq)"
SEVERITY_ORDER = {"禁忌": 0, "嚴重": 1, "中度": 2, "注意": 3}


def _read_csv(name: str) -> list[dict]:
    path = get_settings().data_dir / name
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def normalize_ingredient(raw: str) -> str:
    s = raw.lower()
    s = re.sub(r"\(.*?\)|（.*?）|\[.*?\]", " ", s)
    s = re.sub(rf"\d[\d.,]*\s*{_UNIT}\b(?:\s*/\s*\d*\s*{_UNIT})?", " ", s)
    s = re.sub(r"[^a-z0-9一-鿿\s\-]", " ", s)
    words = [w for w in s.split() if w]
    while len(words) > 1 and words[-1] in SALT_WORDS:
        words.pop()
    return " ".join(words)


def extract_ingredients(text: str | None) -> list[str]:
    """把「主成分略述」拆成正規化後的成分清單。"""
    if not text:
        return []
    parts = re.split(r"[;；,，/、\n]|\s\+\s|;;", text)
    out: list[str] = []
    for p in parts:
        n = normalize_ingredient(p)
        if len(n) >= 3 and n not in out:
            out.append(n)
    return out


def _word_match(keyword: str, base: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])", base) is not None


@dataclass(frozen=True)
class Rule:
    a: str
    b: str
    severity: str
    effect: str
    advice: str


class Knowledge:
    def __init__(self) -> None:
        self.class_rows = _read_csv("classes.csv")
        self.rules = [Rule(**r) for r in _read_csv("interactions.csv")]
        self.notes = _read_csv("notes.csv")
        self.dup_classes = {r["class"] for r in self.class_rows if r["dup"] == "1"}
        self._alias: dict[str, str] = {}
        for n in self.notes:
            self._alias[n["ingredient"].lower()] = n["ingredient"]
            for a in filter(None, n["aliases"].split("|")):
                self._alias[a.strip().lower()] = n["ingredient"]
        for r in self.class_rows:
            self._alias.setdefault(r["keyword"].lower(), r["keyword"])

    # --- 分類 ---
    def classes_of(self, base: str) -> set[str]:
        return {r["class"] for r in self.class_rows if _word_match(r["keyword"], base)}

    def matches(self, spec: str, ingredients: list[str]) -> bool:
        if spec.startswith("@"):
            return any(spec[1:] in self.classes_of(i) for i in ingredients)
        return any(_word_match(spec, i) for i in ingredients)

    # --- 名稱 → 成分 ---
    def alias_ingredient(self, text: str) -> str | None:
        return self._alias.get(text.strip().lower())

    # --- 白話備註 ---
    def note_for(self, ingredients: list[str]) -> dict | None:
        for ing in ingredients:
            for n in self.notes:
                if _word_match(n["ingredient"].lower(), ing):
                    return n
        return None


@lru_cache
def get_knowledge() -> Knowledge:
    return Knowledge()
