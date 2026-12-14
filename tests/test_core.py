import hashlib
import hmac
import base64

from app.cards import compare_text, drug_card, split_for_line
from app.channels import line, slack
from app.compare import analyze, split_names
from app.knowledge import extract_ingredients
from app.rules import crush_advice


def test_ingest_skips_cancelled(db):
    assert db.count() == 13
    assert db.search_name("已註銷") == []


def test_ingredient_normalization():
    assert extract_ingredients("WARFARIN SODIUM 5 MG") == ["warfarin"]
    assert extract_ingredients("ACETAMINOPHEN 250 MG; CHLORPHENIRAMINE MALEATE 2 MG; DEXTROMETHORPHAN HBR 15 MG") == \
        ["acetaminophen", "chlorpheniramine", "dextromethorphan hbr"]
    assert extract_ingredients("PANTOPRAZOLE SODIUM SESQUIHYDRATE 40 MG")[0].startswith("pantoprazole")
    assert extract_ingredients("DEXTROMETHORPHAN HBR 10 MG/5ML") == ["dextromethorphan hbr"]


def test_resolve_by_name_alias_and_virtual(db):
    assert db.resolve("測試普拿疼")["license_no"] == "TEST-0001"
    v = db.resolve("乙醯胺酚")  # 俗稱 → 成分（虛擬藥品，也可能直接命中含該成分的產品）
    assert "acetaminophen" in v["ingredient_list"]
    assert db.resolve("完全不存在的東西xyz", fuzzy=False) is None


def test_symptom_reverse_lookup_prefers_otc(db):
    rows = db.search_indication(["咳嗽", "喉嚨痛"])
    assert rows and rows[0]["name_zh"] == "測試綜合感冒膠囊"   # 命中 2 個關鍵詞
    assert rows[0]["otc"] is True
    assert "測試已註銷藥" not in [r["name_zh"] for r in db.search_indication(["頭痛"])]


def _cmp(db, *names):
    return analyze([db.resolve(n) for n in names])


def test_duplicate_acetaminophen(db):
    res = _cmp(db, "測試普拿疼", "測試綜合感冒膠囊")
    dup = [f for f in res.findings if f.kind == "duplicate"]
    assert dup and "acetaminophen" in dup[0].title
    assert "傷肝" in dup[0].detail


def test_warfarin_nsaid_severe(db):
    res = _cmp(db, "測試可邁丁", "測試布洛芬")
    assert any(f.kind == "interaction" and f.severity == "嚴重" for f in res.findings)


def test_same_class_duplicate_nsaid(db):
    res = _cmp(db, "測試布洛芬", "測試鎮痛膜衣錠")
    assert any("NSAID" in f.title for f in res.findings if f.kind == "duplicate")


def test_contraindicated_pairs(db):
    assert any(f.severity == "禁忌" for f in _cmp(db, "測試威而鋼", "測試硝酸甘油").findings)
    assert any(f.severity == "禁忌" for f in _cmp(db, "測試素果", "測試克拉黴素").findings)


def test_ssri_dextromethorphan(db):
    res = _cmp(db, "測試安慰劑舒眠錠", "測試止咳糖漿")
    assert any("血清素" in f.detail for f in res.findings)


def test_no_findings_message(db):
    res = _cmp(db, "測試普拿疼", "測試止咳糖漿")
    assert not [f for f in res.findings if f.severity in ("禁忌", "嚴重")]
    assert "不代表絕對安全" in compare_text(_cmp(db, "測試止咳糖漿", "測試克拉黴素"))


def test_ten_drugs_fast(db):
    import time
    names = ["測試普拿疼", "測試綜合感冒膠囊", "測試布洛芬", "測試可邁丁", "測試素果",
             "測試克拉黴素", "測試威而鋼", "測試硝酸甘油", "測試安慰劑舒眠錠", "測試止咳糖漿"]
    t = time.perf_counter()
    res = _cmp(db, *names)
    assert time.perf_counter() - t < 0.5
    assert len(res.findings) >= 5


def test_crush_rules(db):
    assert crush_advice(db.resolve("測試長效硝苯地平"))[0] == "no"
    assert crush_advice(db.resolve("測試腸溶潘妥洛克"))[0] == "no"
    assert crush_advice(db.resolve("測試硝酸甘油"))[0] == "no"
    assert crush_advice(db.resolve("測試綜合感冒膠囊"))[0] == "caution"
    assert crush_advice(db.resolve("測試普拿疼"))[0] == "ok"
    assert crush_advice(db.resolve("測試止咳糖漿"))[0] == "not_needed"


def test_card_has_plain_points(db):
    card = drug_card(db.resolve("測試素果"))
    assert "睡前" in card and "能不能磨粉" in card and "禁忌" in card


def test_split_names():
    assert split_names("阿斯匹靈、可邁丁, 普拿疼\n布洛芬+胃藥") == ["阿斯匹靈", "可邁丁", "普拿疼", "布洛芬", "胃藥"]


def test_split_for_line_limits():
    out = split_for_line("\n\n".join(["x" * 1000] * 30))
    assert len(out) <= 5 and all(len(m) <= 5000 for m in out)


def test_line_signature():
    body = b'{"events":[]}'
    sig = base64.b64encode(hmac.new(b"sec", body, hashlib.sha256).digest()).decode()
    assert line.verify_signature(body, sig, "sec")
    assert not line.verify_signature(body, sig, "other")
    assert not line.verify_signature(body, "", "sec")


def test_slack_signature_and_replay():
    body, ts = b"token=x", "1700000000"
    sig = "v0=" + hmac.new(b"s", f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    assert slack.verify_signature(body, ts, sig, "s", now=1700000100)
    assert not slack.verify_signature(body, ts, sig, "s", now=1700001000)  # 超過 5 分鐘
    assert not slack.verify_signature(body, ts, sig, "x", now=1700000100)


def test_text_flow_without_llm(db, monkeypatch):
    from app.agent import Assistant
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    a = Assistant(db)
    out = a.handle_text("u1", "測試可邁丁，測試布洛芬")
    assert "🔴" in out and "出血" in out
    assert "清單共" in a.handle_text("u1", "加入 測試素果")
    assert "已比對 3 項" in a.handle_text("u1", "比對")
    assert "已清除" in a.handle_text("u1", "清除")


def test_merge_detailed_ingredients(tmp_path):
    import json
    from pathlib import Path
    from app.db import DrugDB
    from app.ingest import build, load_records, merge_ingredients
    base = load_records((Path(__file__).parent / "fixtures" / "sample_drugs.json").read_bytes())
    path = tmp_path / "m.db"
    build(base, path)
    detail = [
        {"許可證字號": "TEST-0002", "成分名稱": "ACETAMINOPHEN", "含量": "250", "單位": "MG", "處方標示": "有效成分"},
        {"許可證字號": "TEST-0002", "成分名稱": "CAFFEINE ANHYDROUS", "含量": "30", "單位": "MG", "處方標示": "有效成分"},
        {"許可證字號": "TEST-0002", "成分名稱": "STARCH", "含量": "10", "單位": "MG", "處方標示": "賦形劑"},
    ] + [{"許可證字號": r["許可證字號"], "成分名稱": r["主成分略述"], "含量": "", "單位": "", "處方標示": "有效成分"}
         for r in base if r["註銷狀態"] == "未註銷" and r["許可證字號"] != "TEST-0002"]
    upd, _ = merge_ingredients(path, load_records(json.dumps(detail, ensure_ascii=False).encode()))
    assert upd == 13
    d = DrugDB(path).get("TEST-0002")
    assert d["ingredient_list"] == ["acetaminophen", "caffeine"]   # 賦形劑被略過、鹽類後綴被正規化


def test_merge_refuses_low_match(tmp_path):
    import pytest
    from pathlib import Path
    from app.ingest import build, load_records, merge_ingredients
    path = tmp_path / "l.db"
    build(load_records((Path(__file__).parent / "fixtures" / "sample_drugs.json").read_bytes()), path)
    with pytest.raises(SystemExit):
        merge_ingredients(path, [{"許可證字號": "NOPE", "成分名稱": "X"}])
    with pytest.raises(SystemExit):
        merge_ingredients(path, [{"foo": "bar"}])
