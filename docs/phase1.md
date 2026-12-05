# 個人盤口分析站 · 第一期

這個目錄把現有的馬會足球快照，擴成一個要登入先睇到的分析站。公開頁 `index.html`、live worker（`wrangler.toml` → `src/worker_kv.js`）同每日更新 workflow 沒有改做這個產品。個人站係另一個 worker，分析資料放在另一個 KV，未登入讀不到。

介面係繁體中文（香港）。時間標示香港時間。只作盤口分析，不是投注建議，亦不是香港賽馬會或 Polymarket 的官方網站。

## 本機啟動

```bash
export PERSONAL_SITE_PASSWORD='自己設定，不要寫入 repo'
python3 -m personal serve
```

瀏覽器開 `http://127.0.0.1:8765`。未設定密碼時程式會拒絕啟動，沒有預設密碼。

更新公開來源（不部署、不發送）：

```bash
python3 -m personal build --network
```

只印 Telegram 待發稿、不發送：

```bash
python3 -m personal telegram-preview
```

測試：

```bash
python3 -m unittest tests.test_phase1 -v
```

## 這一期有什麼

- 足球名單：馬會有賠率的場次，今日同之後幾日，可按日期、聯賽、水位、狀態、關鍵字篩選。
- 單場文字報告：級別甲／乙／丙，主客和、讓球高低水、開售盤種、本庫開盤同其後改水。
- 讓球比較：沿用已核實的規則。同一盤口；先用平\*；否則用已剔除馬\*、最小值、最大值同空白之後的中位。差 ≥ +0.05 高水，≤ −0.05 低水，其間近水。水位 = 十進制 − 1。「两」按現有解析正規成「兩」。
- 入球大細：有馬會價，外圍一律標「無比較」，不估算。
- 改水：由 `odds_history.json` 的輪詢比較得出。第一個價係本庫最早報價，不是已證明的馬會開盤。之後價格不同先記一筆改水。
- 預測市場：公開 Gamma 搜尋同 `hong-kong` 標籤，另加恆生、港交所、香港足球。今次收集見 `personal/data/polymarket.json`。沒有下單、錢包或私人帳戶。CLOB 只做一次中間價讀取檢查。
- 新聞：香港電台體育、東方日報體育用直接 RSS。有線體育、明報、香港01、商業電台、SportsRoad 經 Google News RSS，頁上會註明。沒有改任何線上流程。
- 回測：讓球高水、平注、按條件分段結算（包括分盤）。引擎會跑。本庫沒有完整球季，所以結果頁會寫明覆蓋不足。
- 觀察名單同注碼紀錄：寫入本機 `personal/data/private/`（已 gitignore）。紀錄不會送到莊家。
- 問盤：只用本地快照的規則整理，沒有呼叫收費模型。
- API：除登入以外都要 session cookie。預設只聽本機。
- Telegram：`personal/telegram_report.py` 只組稿同可選寫入待發箱。`send()` 會拒絕。個人 Worker 的發送接口同樣回 403。

## 公開網址（獨立 worker）

個人站的名字係 `hkjc-personal-preview`，設定檔係 `wrangler.personal.toml`。靜態殼（HTML／CSS／JS）可以公開下載。賠率、報告、預測市場、新聞、回測同問盤都要 session cookie 先讀到，資料在 binding `DESK_KV`。

Cookie 係 `psession`，屬性係 `Secure`、`HttpOnly`、`SameSite=Lax`。登入用 `PERSONAL_SITE_PASSWORD` 做 HMAC，所以唔使靠單機記憶體。登出會清 cookie，並在 KV 寫一條撤銷紀錄。沒有預設密碼。

部署只可以走個人設定，唔好行 `npm run deploy` 或 `wrangler deploy`（無 `--config` 時會用 live `wrangler.toml`）。

```bash
# 1. 只建立個人 KV，唔部署 live worker
npx wrangler kv namespace create PERSONAL_DESK --config wrangler.personal.toml

# 2. 把印出的 namespace id 放在環境變數，不要寫入 repo 或 toml
export PERSONAL_KV_NAMESPACE_ID='上面印出的 id'
export CLOUDFLARE_ACCOUNT_ID='帳號 id'
export CLOUDFLARE_API_TOKEN='只寫個人 KV 的 token；腳本會拒絕 live namespace id'

# 3. 部署個人 worker。id 只寫入已 gitignore 的 wrangler.personal.local.toml（repo 根目錄）。
#    設定若放在 /tmp，Wrangler 會搵唔到 src/personal_worker.js。不要 commit 這個檔。
python3 -m personal deploy
# 或者：npm run deploy:personal

# 4. 密碼只放 Cloudflare secret，名稱係 PERSONAL_SITE_PASSWORD
#    呢條會問你輸入密碼，不會把密碼放在命令列，亦不會用 live wrangler.toml
python3 -m personal secret
```

不要在 repo 根目錄直接行 `npx wrangler secret put` 或 `npx wrangler deploy`。沒有指定個人設定時，Wrangler 會用 `wrangler.toml`，那是 live worker。

`python3 -m personal deploy` 會拒絕 name 唔係 `hkjc-personal-preview`、main 唔係 `src/personal_worker.js`，以及 namespace id 等於 `wrangler.toml` 裡 live KV 的情況。Wrangler 自己的輸出可能包含 namespace id，不要把那段 log 貼回 repo 或 PR。

部署成功後，網址係 Wrangler 印出的 `hkjc-personal-preview.<account>.workers.dev`。這個環境沒有 Cloudflare token，所以尚未真正發佈，上面的網址要等這一步先出現。

第一次有資料要跑：

```bash
python3 -m personal publish --network --merge-kv-history
```

未設定上面三個環境變數時，這條指令會停止而且不上傳。`--dry-run` 只寫 `personal/data/kv-bundle/`（已 gitignore）。

## 自動更新

`.github/workflows/personal-refresh.yml` 同每日公開頁 workflow 分開。約每 30 分鐘（`17,47 * * * *`）加 `workflow_dispatch`。GitHub 排程可能延遲，不是逐口改水。

它會：

1. checkout，權限只有 `contents: read`，沒有 commit 或 push。
2. 清空 live ingest 同 Cloudflare token 之後先跑 `run_daily.py`，避免把這輪寫入 live worker。足球查詢字串仍然來自公開的 `hkjc-football-scraper`。失敗就沿用 checkout 裡已有的 `comparisons.json`。
3. 用 `python3 -m personal publish --network --merge-kv-history` 抓 Polymarket 同 RSS，合併個人 KV 裡的水位史，只上傳 `desk:` 鍵。

GitHub repo secrets 要有這三個名稱（值不要寫入 repo）：

- `CLOUDFLARE_API_TOKEN`
- `CLOUDFLARE_ACCOUNT_ID`
- `PERSONAL_KV_NAMESPACE_ID`

`PERSONAL_KV_NAMESPACE_ID` 必須同部署 worker 時用的 namespace 相同，而且不可以係 live `ODDS_KV`。水位史存在 `desk:odds_history`，API 不會把它原檔交出去。沿用 `run_daily.py` 的 6 萬行上限，所以 30 分鐘一輪大約只保留最近數日，不是完整球季。

打包大約 16 個 `desk:` 鍵。30 分鐘一輪約 750 次 KV 寫入，低過免費方案每日 1000 次，私人觀察名單另計。足球名單同「香港非體育、未結束」市場名單係細鍵。改篩選去已結束市場，或打開其中一個，先會讀較大的分片。

快照、Polymarket 收集同新聞收集都不要再 commit。`personal/data/polymarket.json`、`news.json`、`kv-bundle/` 已 gitignore。

## 仍然未做完

- 全部盤種：查詢仍然只解析 HAD／HDC／HIL（同批的 EHA／EDC／EHL 要代碼出現先列名）。`sellingPools` 見到波膽、首名入球、總入球、入球單雙、半全場、讓球主客和，但未解析賠率。其餘代碼只列代碼。GraphQL 查詢字串受白名單限制，未再發現一套已核實的全盤種查詢。
- 逐口改水：官方 `updateAt` 往往不是每一口都前進。個人站約每 30 分鐘一輪，而且 GitHub 排程可能延遲。這仍然不是馬會逐口時鐘。
- 一季歷史：水位史由 2026-12-02 的短窗開始。自動更新沿用 6 萬行上限，高頻之後大約只保留最近數日。回測骨架可跑，不能當成 2025/26 全季結論。
- 大細外圍：公開 Tipsme 頁未證明能對上同一大細線。
- 預測市場：英文索引為主（中文關鍵字搜尋回傳 0）。這是可重複收集，不是已核對的完整清單。
- Telegram 目的地未確認，所以沒有發送。
- 個人 worker 的程式同 Action 已寫好，但這個環境沒有 Cloudflare token，所以還沒有公開網址。要等上面的部署步驟同三個 repo secrets。登出撤銷依賴 KV，有短暫最終一致的窗口；瀏覽器會先清掉 cookie。

## 明確不做

- 不改公開 Pages、不改現有 live worker、不改每日 workflow 的行為。
- 不合入 `main`。Pages 由 main 根目錄公開，合入會把個人檔案變成無密碼下載。
- 不申請或使用要付費 key 的接口（包括 Tipsme REST）。
- 不把密碼、token、webhook、credential id 或伺服器位址寫入 repo。
- 不在 Polymarket 落注或接錢包。
