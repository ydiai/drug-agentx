# 藥品大全 AI Agent（LINE / Slack）

台灣藥品查詢機器人：症狀反查、白話用藥重點、多藥比對、藥袋 OCR。藥品資料來自食藥署開放資料（藥品許可證），部署由 GitHub Actions 自動完成。

## 功能對照

| 需求 | 做法 |
|---|---|
| 模糊描述症狀反查 | Claude 把口語轉成標準關鍵詞 → 查許可證「適應症」欄位，非處方藥優先（`search_by_symptom`） |
| 飯前飯後 / 能否磨粉 / 禁忌 | **確定性規則**（`rules.py` + `data/notes.csv`），不讓 LLM 猜：緩釋、腸溶、舌下、軟膠囊一律標「不可磨粉」 |
| 一次比對 5~10 種藥 | `compare.py` 純規則，毫秒級：成分重複、同類藥重複、`data/interactions.csv` 的交互作用（禁忌／嚴重／中度／注意） |
| LINE / Slack | `/line/webhook`、`/slack/events`、`/slack/command`（`/drug`，回覆僅提問者可見） |
| OCR | 拍藥袋/藥盒 → Claude 視覺讀文字 → 回資料庫比對 → 自動加入清單並比對（只讀文字，不做藥丸外觀辨識） |

使用方式（LINE / Slack 私訊）：
- 直接列出多種藥：`可邁丁、布洛芬、普拿疼` → 秒回比對
- 傳藥袋照片（可連傳多張，會累積比對）
- `加入 藥名`、`清單`、`比對`、`清除`
- 自然語言：`喉嚨卡卡一直咳，有什麼藥？`、`素果睡前吃嗎？能磨粉嗎？`

## 部署（GitHub Actions → Google Cloud Run）

1. **GCP 一次性設定**：建立 Artifact Registry repo、Cloud Run 服務帳號、Workload Identity Federation（讓 GitHub 免金鑰登入）。
2. **Secret Manager** 建立：`anthropic-api-key`、`line-channel-secret`、`line-channel-access-token`、`slack-signing-secret`、`slack-bot-token`、`api-token`，並讓 Cloud Run 執行身分可讀取。沒用到的通道可先放空字串。
3. **GitHub → Settings → Variables**（非 secrets）：
   `GCP_PROJECT_ID`、`GCP_REGION`（如 asia-east1）、`AR_REPO`、`GCP_WIF_PROVIDER`、`GCP_SERVICE_ACCOUNT`，選填 `SERVICE_NAME`、`DRUG_DATA_URL`、`DRUG_INGREDIENT_URL`。
4. push 到 `main` 即部署；每週一凌晨也會自動重抓資料並重新部署。流程：pytest → 下載食藥署資料建 SQLite → build image → 部署 → `/healthz` 檢查。
5. 把輸出的網址填入 LINE Developers（Webhook URL）與 Slack App（Event Subscriptions：`app_mention`、`message.im`、`files:read`；Slash Command `/drug`）。

> `--no-cpu-throttling --min-instances=1 --max-instances=1`：webhook 先回 200 再背景處理（Slack 3 秒限制），所以 CPU 要常駐；使用者清單存在記憶體，所以限單一實例。要多實例請把 `app/store.py` 換成 Redis。這組設定會有固定費用，想省錢可改用 Fly.io / Render（同一個 Dockerfile）。

## 本機執行

```bash
pip install -r requirements-dev.txt
cp .env.example .env            # 填入金鑰後 export
python -m app.ingest            # 或 --file 已下載的 zip/csv/json
uvicorn app.main:app --reload
python -m pytest
```

## 必讀：限制與需要你確認的事

- **資料下載網址**：預設值是依食藥署網址格式推測的，我沒能在沙箱內實際下載驗證。請到[資料集頁面](https://data.fda.gov.tw/frontsite/data/DataAction.do?method=doDetail&infoId=37)複製真實連結設為 `DRUG_DATA_URL`；`ingest` 偵測到少於 1000 筆會讓部署失敗，不會上線壞資料。欄位名稱依官方公布的欄位清單撰寫。
- **詳細處方成分（選填）**：設定 `DRUG_INGREDIENT_URL`（InfoId=43 的下載連結）後，匯入時會用它取代粗略的「主成分略述」，重複用藥與交互作用比對更準。官方欄位表我沒能驗證，程式以關鍵字自動偵測欄位（許可證欄含「許可證字號」、成分欄含「成分」），賦形劑列會略過；認不得欄位或比對率低於 50% 時會讓部署失敗，不會蓋掉原有資料。
- **交互作用規則庫是精選的 ~60 條常見高風險組合**（華法林、NSAID、他汀、硝酸鹽+PDE5、血清素症候群等），不是完整資料庫。「沒發現」不等於安全，訊息已如此註明。擴充請直接編輯 `data/interactions.csv`；建議請藥師審閱後再上線。
- **白話備註（`data/notes.csv`）目前涵蓋 48 種常見成分**，其餘藥品會顯示「請依藥袋或詢問藥師」。許可證資料本身沒有飯前飯後與禁忌欄位；想擴充可接食藥署「藥品詳細處方成分」(InfoId=43) 或仿單資料。
- **這是醫療相關服務**：只提供資訊，不給劑量、不診斷；危險症狀會導向就醫/119。正式對外前建議找藥師做內容審閱，並評估個資與法遵（訊息可能含健康資訊——程式不記錄使用者內容，Slack 指令回覆為私人可見）。
