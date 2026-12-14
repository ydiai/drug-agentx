"""集中管理環境變數。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str
    model: str
    ocr_model: str
    db_path: Path
    data_dir: Path
    line_channel_secret: str
    line_channel_token: str
    slack_signing_secret: str
    slack_bot_token: str
    drug_data_url: str
    ingredient_data_url: str


@lru_cache
def get_settings() -> Settings:
    e = os.environ.get
    model = e("CLAUDE_MODEL", "claude-sonnet-5-5")
    return Settings(
        anthropic_api_key=e("ANTHROPIC_API_KEY", ""),
        model=model,
        ocr_model=e("OCR_MODEL", model),
        db_path=Path(e("DRUG_DB_PATH", str(ROOT / "data" / "drugs.db"))),
        data_dir=ROOT / "data",
        line_channel_secret=e("LINE_CHANNEL_SECRET", ""),
        line_channel_token=e("LINE_CHANNEL_ACCESS_TOKEN", ""),
        slack_signing_secret=e("SLACK_SIGNING_SECRET", ""),
        slack_bot_token=e("SLACK_BOT_TOKEN", ""),
        # 食藥署「未註銷藥品許可證資料集」(InfoId=37，ZIP)。此預設網址格式為推測，
        # 請至 https://data.fda.gov.tw/frontsite/data/DataAction.do?method=doDetail&infoId=37 複製實際下載連結，
        # 設為環境變數或 GitHub repo variable DRUG_DATA_URL。
        # 選填：食藥署「藥品詳細處方成分資料集」(InfoId=43) 下載連結；設定後會取代粗略的「主成分略述」
        ingredient_data_url=e("DRUG_INGREDIENT_URL", ""),
        drug_data_url=e("DRUG_DATA_URL") or
        "https://data.fda.gov.tw/opendata/exportDataList.do?method=ExportData&InfoId=37&logType=4",
    )
