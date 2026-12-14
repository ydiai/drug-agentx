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

_PAREN_RE = re.compile(r"\(.*?\)|（.*?）|\[.*?\]")
_UNIT_RE = re.compile(rf"\d[\d.,]*\s*{_UNIT}\b(?:\s*/\s*\d*\s*{_UNIT})?")
_CLEAN_RE = re.compile(r"[^a-z0-9一-鿿\s\-]")
_SPLIT_ING_RE = re.compile(r"[;；,，/、\n]|\s\+\s|;;")


def _read_csv(name: str) -> list[dict]:
    path = get_settings().data_dir / name
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def normalize_ingredient(raw: str) -> str:
    s = raw.lower()
    s = _PAREN_RE.sub(" ", s)
    s = _UNIT_RE.sub(" ", s)
    s = _CLEAN_RE.sub(" ", s)
    words = [w for w in s.split() if w]
    while len(words) > 1 and words[-1] in SALT_WORDS:
        words.pop()
    return " ".join(words)


def extract_ingredients(text: str | None) -> list[str]:
    """把「主成分略述」拆成正規化後的成分清單。"""
    if not text:
        return []
    parts = _SPLIT_ING_RE.split(text)
    out: list[str] = []
    for p in parts:
        n = normalize_ingredient(p)
        if len(n) >= 3 and n not in out:
            out.append(n)
    return out


def _compile_word_pattern(keyword: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])")


def _word_match(keyword: str, base: str) -> bool:
    return _compile_word_pattern(keyword).search(base) is not None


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
        self._compiled_classes: list[tuple[str, re.Pattern[str]]] = [
            (r["class"], _compile_word_pattern(r["keyword"])) for r in self.class_rows
        ]
        self._pattern_cache: dict[str, re.Pattern[str]] = {}
        self._class_cache: dict[str, set[str]] = {}
        self._alias: dict[str, str] = {}
        for n in self.notes:
            self._alias[n["ingredient"].lower()] = n["ingredient"]
            for a in filter(None, n["aliases"].split("|")):
                self._alias[a.strip().lower()] = n["ingredient"]
        for r in self.class_rows:
            self._alias.setdefault(r["keyword"].lower(), r["keyword"])

    def _pattern(self, keyword: str) -> re.Pattern[str]:
        pat = self._pattern_cache.get(keyword)
        if pat is None:
            pat = _compile_word_pattern(keyword)
            self._pattern_cache[keyword] = pat
        return pat

    # --- 分類 ---
    def classes_of(self, base: str) -> set[str]:
        cached = self._class_cache.get(base)
        if cached is not None:
            return cached
        found = {cls for cls, pat in self._compiled_classes if pat.search(base) is not None}
        self._class_cache[base] = found
        return found

    def matches(self, spec: str, ingredients: list[str]) -> bool:
        if spec.startswith("@"):
            cls_name = spec[1:]
            return any(cls_name in self.classes_of(i) for i in ingredients)
        pat = self._pattern(spec)
        return any(pat.search(i) is not None for i in ingredients)

    # --- 名稱 → 成分 ---
    def alias_ingredient(self, text: str) -> str | None:
        return self._alias.get(text.strip().lower())

    # --- 白話備註 ---
    def note_for(self, ingredients: list[str]) -> dict | None:
        for ing in ingredients:
            for n in self.notes:
                if self._pattern(n["ingredient"].lower()).search(ing) is not None:
                    return n
        return None


@lru_cache
def get_knowledge() -> Knowledge:
    return Knowledge()
