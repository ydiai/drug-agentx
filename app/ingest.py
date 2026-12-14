"""下載（或讀取本機）食藥署藥品許可證資料並建立 SQLite。

用法：
  python -m app.ingest                      # 下載 DRUG_DATA_URL
  python -m app.ingest --file path.zip|csv|json|rdf
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import httpx

from .config import get_settings
from .db import SCHEMA

FIELD_MAP = {
    "許可證字號": "license_no", "中文品名": "name_zh", "英文品名": "name_en",
    "適應症": "indication", "劑型": "form", "藥品類別": "category",
    "管制藥品分類級別": "controlled", "主成分略述": "ingredients", "用法用量": "usage",
    "製造商名稱": "maker", "申請商名稱": "applicant", "註銷狀態": "_status",
}

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; drug-agent-ingest/1.0)",
}


def _decode(b: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "big5", "cp950"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")


def _parse_rdf_records(rdf_bytes: bytes) -> list[dict]:
    root = ET.fromstring(_decode(rdf_bytes))
    records: list[dict] = []
    for elem in root.iter():
        fields: dict[str, str] = {}
        for child in elem:
            tag = child.tag.split("}", 1)[-1].strip()
            text = "".join(child.itertext()).strip()
            if tag and text and tag not in fields:
                fields[tag] = text
        if "許可證字號" in fields:
            records.append(fields)
    return records


def load_records(blob: bytes) -> list[dict]:
    """自動辨識 zip（含 json/csv/rdf/xml）/ json / csv / rdf。"""
    if blob[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            target = next(
                (n for n in names if n.lower().endswith((".json", ".csv", ".rdf", ".xml"))),
                None,
            )
            if not target:
                raise ValueError(f"ZIP 內找不到支援的資料檔（.json/.csv/.rdf/.xml），實際內容：{names}")
            return load_records(z.read(target))
    text = _decode(blob).lstrip()
    if text.startswith("<?xml") or text.startswith("<rdf") or "<RDF" in text[:200]:
        return _parse_rdf_records(blob)
    if text.startswith(("[", "{")):
        data = json.loads(text)
        return data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))
    return list(csv.DictReader(io.StringIO(text)))


def build(records: list[dict], db_path: Path) -> int:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    rows, seen = [], set()
    for rec in records:
        r = {v: (rec.get(k) or "").strip() for k, v in FIELD_MAP.items()}
        status = r.pop("_status")
        if status and status != "未註銷":  # 已註銷的不收
            continue
        if not r["license_no"] or r["license_no"] in seen:
            continue
        seen.add(r["license_no"])
        rows.append((r["license_no"], r["name_zh"], r["name_en"], r["indication"], r["form"],
                     r["category"], r["controlled"], r["ingredients"], r["usage"], r["maker"], r["applicant"]))
    conn.executemany(
        "INSERT INTO drugs(license_no,name_zh,name_en,indication,form,category,controlled,ingredients,usage,maker,applicant)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    return len(rows)


def _find_col(keys, *, must, avoid=()):
    for k in keys:
        if any(m in k for m in must) and not any(a in k for a in avoid):
            return k
    return None


def merge_ingredients(db_path: Path, records: list[dict], min_match: float = 0.5) -> tuple[int, int]:
    """用「藥品詳細處方成分」資料集覆蓋許可證裡的「主成分略述」。

    欄位名稱以關鍵字自動偵測（官方欄位表我沒能在沙箱內驗證）：許可證欄含「許可證字號」，
    成分欄含「成分」但不含「含量/單位/代碼」。有「賦形」相關欄位時，賦形劑列會被略過。
    比對率低於 min_match 時不覆蓋，以免誤蓋好資料。回傳 (更新筆數, 資料集內許可證數)。
    """
    if not records:
        raise SystemExit("成分資料集是空的")
    keys = list(records[0].keys())
    lic = _find_col(keys, must=("許可證字號",))
    ing = _find_col(keys, must=("成分名稱", "成分"), avoid=("含量", "單位", "代碼", "備註"))
    exc = _find_col(keys, must=("賦形", "處方標示", "成分屬性"))
    if not lic or not ing:
        raise SystemExit(f"認不得成分資料集的欄位：{keys}（需要含「許可證字號」與「成分名稱」的欄位）")
    by_lic: dict[str, list[str]] = {}
    for r in records:
        name = (r.get(ing) or "").strip()
        if not name or (exc and "賦形" in (r.get(exc) or "")):
            continue
        lst = by_lic.setdefault((r.get(lic) or "").strip(), [])
        if name not in lst:
            lst.append(name)
    conn = sqlite3.connect(db_path)
    have = {x[0] for x in conn.execute("SELECT license_no FROM drugs")}
    hit = have & by_lic.keys()
    if not have or len(hit) / len(have) < min_match:
        conn.close()
        raise SystemExit(f"成分資料集只比對到 {len(hit)}/{len(have)} 筆許可證，低於門檻，未覆蓋")
    conn.executemany("UPDATE drugs SET ingredients=? WHERE license_no=?",
                     [("; ".join(by_lic[k]), k) for k in hit])
    conn.commit()
    conn.close()
    return len(hit), len(by_lic)


def _download_bytes(url: str, timeout: float = 300.0, retries: int = 4, delay: float = 3.0) -> bytes:
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True, headers=DEFAULT_HEADERS) as client:
                resp = client.get(url)
                resp.raise_for_status()
                if not resp.content:
                    raise httpx.RemoteProtocolError("empty response body", request=resp.request)
                return resp.content
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(delay * attempt)
    assert last_exc is not None
    raise last_exc


def _fetch(path: str | None, url: str) -> bytes:
    if path:
        return Path(path).read_bytes()
    return _download_bytes(url, timeout=300.0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file")
    ap.add_argument("--out")
    ap.add_argument("--ingredients-file", help="藥品詳細處方成分資料集（InfoId=43）本機檔")
    a = ap.parse_args()
    s = get_settings()
    if a.file:
        blob = Path(a.file).read_bytes()
    else:
        print(f"下載 {s.drug_data_url}")
        blob = _download_bytes(s.drug_data_url, timeout=300.0)
    n = build(load_records(blob), Path(a.out) if a.out else s.db_path)
    if n < 1000 and not a.file:
        sys.exit(f"只匯入 {n} 筆，資料異常，中止")
    print(f"完成：{n} 筆未註銷藥品")
    if a.ingredients_file or s.ingredient_data_url:
        out = Path(a.out) if a.out else s.db_path
        upd, total = merge_ingredients(out, load_records(_fetch(a.ingredients_file, s.ingredient_data_url)))
        print(f"已用詳細處方成分覆蓋 {upd} 筆（成分資料集共 {total} 張許可證）")


if __name__ == "__main__":
    main()
