"""多藥比對：重複用藥 + 交互作用（確定性規則，毫秒級）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .knowledge import SEVERITY_ORDER, get_knowledge


@dataclass
class Finding:
    kind: str                  # duplicate | interaction
    severity: str              # 禁忌/嚴重/中度/注意  (重複用藥用「重複」)
    drugs: list[str]
    title: str
    detail: str
    advice: str = ""


@dataclass
class CompareResult:
    names: list[str]
    findings: list[Finding] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)


NAME_SPLIT = re.compile(r"[,\n，、;；]+|\s*\+\s*")


def split_names(text: str) -> list[str]:
    return [t.strip() for t in NAME_SPLIT.split(text) if t.strip()]


def analyze(drugs: list[dict]) -> CompareResult:
    kn = get_knowledge()
    labels = [d.get("name_zh") or d.get("name_en") or "?" for d in drugs]
    res = CompareResult(names=labels)
    n = len(drugs)

    # 1) 成分重複
    by_ing: dict[str, set[int]] = {}
    for i, d in enumerate(drugs):
        for ing in d.get("ingredient_list", []):
            by_ing.setdefault(ing, set()).add(i)
    dup_pairs: set[frozenset[int]] = set()
    for ing, idxs in by_ing.items():
        if len(idxs) >= 2:
            dup_pairs.update(frozenset((a, b)) for a in idxs for b in idxs if a < b)
            extra = ""
            if "acetaminophen" in ing or "paracetamol" in ing:
                extra = "乙醯胺酚過量會傷肝，常見於感冒藥、止痛藥，請務必確認每日總量。"
            res.findings.append(Finding(
                "duplicate", "重複", [labels[i] for i in sorted(idxs)],
                f"成分重複：{ing}",
                f"{'、'.join(labels[i] for i in sorted(idxs))} 都含有同一成分「{ing}」。" + extra,
                "請不要同時服用，向醫師或藥師確認是否需要只留一種。",
            ))

    # 2) 同類藥重複（不同成分，但作用機轉相同）
    for cls in kn.dup_classes:
        idxs = [i for i, d in enumerate(drugs)
                if any(cls in kn.classes_of(x) for x in d.get("ingredient_list", []))]
        if len(idxs) >= 2 and not all(frozenset(p) in dup_pairs for p in
                                      [(a, b) for a in idxs for b in idxs if a < b]):
            res.findings.append(Finding(
                "duplicate", "重複", [labels[i] for i in idxs],
                f"同類藥物重複：{cls}",
                f"{'、'.join(labels[i] for i in idxs)} 屬於同一類藥物（{cls}），作用與副作用會疊加。",
                "除非醫師刻意開立，否則通常不會同時使用兩種同類藥，請向醫師或藥師確認。",
            ))

    # 3) 交互作用
    seen: set[tuple] = set()
    for rule in kn.rules:
        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                if kn.matches(rule.a, drugs[i].get("ingredient_list", [])) and \
                   kn.matches(rule.b, drugs[j].get("ingredient_list", [])):
                    key = (min(i, j), max(i, j), rule.a, rule.b)
                    if key in seen:
                        continue
                    seen.add(key)
                    res.findings.append(Finding(
                        "interaction", rule.severity, [labels[i], labels[j]],
                        f"{labels[i]} ＋ {labels[j]}", rule.effect, rule.advice))

    # 重複用藥排最前面，其後依嚴重度排序
    res.findings.sort(key=lambda f: SEVERITY_ORDER.get(f.severity, -1))
    return res
