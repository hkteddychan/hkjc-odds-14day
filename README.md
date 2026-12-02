# 賽馬雷達 · 足智彩盤口情報（Racing Intelligence Platform）

公開頁（靜態）：[https://hkteddychan.github.io/hkjc-odds-14day/](https://hkteddychan.github.io/hkjc-odds-14day/)

比較香港馬會足智彩（主客和 HAD / 讓球 HDC / 大細 HIL）與同一盤口的外圍亞洲盤水位，並提供賠率異動雷達、賽後報告與策略回測。語言為繁體中文（香港），所有時間以香港時間（HKT, UTC+8）標示。只作盤口分析，不是投注建議。

資料來源為公開路徑：馬會 GraphQL（`https://info.cld.hkjc.com/graphql/base/`）及 [Tipsme](https://tipsme.hk/) 公開頁。

## 架構

```
run_daily.py            抓馬會場次/賠率 + 馬會官方賽果 + Tipsme 外圍
  ├─ comparisons.json   當日對比快照（每場一筆，含 HAD/HDC/HIL/外圍共識）
  ├─ odds_history.json  每次抓取追加一輪價位 → 開盤/收市軌跡（聰明錢分析用）
  ├─ raw/               原始 GraphQL 回應（gitignore）
  └─ D1 dual-write      有 transport 設定時同步寫入 Cloudflare D1

generate_site.py        重算水位標籤 → 產生頁面
  ├─ index.html         公開頁（= terminal.html，深色 tabbed UI）
  ├─ terminal.html      同一份 UI，保留舊檔名方便對照
  └─ src/snapshot.js    Worker 的 / 路由所用 HTML 快照

post_race_report.py     由官方賽果產生賽後報告 → latest_report.json + reports/<meeting>.json
db_sync.py              comparisons → D1 payload，含 ingest transport
src/worker.js           API 層：D1 查詢（meetings/race/report/history/backtest）
schema.sql              D1 schema
```

## 每日更新

```bash
python3 run_daily.py          # 抓馬會 + 官方賽果 + Tipsme，寫 comparisons/odds_history
python3 post_race_report.py   # 產生賽後報告（揀已結算場次最多的 meeting）
python3 generate_site.py      # 產生 index.html / terminal.html / src/snapshot.js
python3 report_high_water.py  # 印出 |水位差| >= 0.10 的顯著場次
```

`run_daily.py` 完整跑約 2 分鐘（馬會分 27 個 batch + Tipsme 逐場抓），600 秒前台限制下需放背景執行。

## 前端（4 個 tab）

1. **即時賠率** — 聯賽 pill 篩選、每場 runner 表（主客和 / 隱含概率 / 開盤 / 異動 / 走勢 sparkline）、★ 心水（存 localStorage）。點一行可展開多線賠率圖。
2. **異動雷達** — 跨場次賠率異動排行，可篩「跌幅 >20%」「獨贏 <5倍」「心水」。
3. **賽後報告** — KPI 卡（聰明錢 ROI／大熱倒灶／冷門起飛／已結算場次）+ 繁體中文敘述。
4. **歷史與回測** — 打 `/api/history` 與 `/api/backtest`（需 D1）。

第 1–3 頁完全靜態可用；第 4 頁在無 D1 時會顯示「未能連線」而不會爆。

## 部署

### 1. 建立 D1

```bash
npx wrangler d1 create hkjc-odds-db
# 把回傳的 database_id 貼進 wrangler.toml 取代 REPLACE_WITH_D1_DATABASE_ID
npx wrangler d1 execute hkjc-odds-db --remote --file=schema.sql
```

### 2. 設定 ingest 密鑰

```bash
npx wrangler secret put WORKER_INGEST_SECRET
```

本機開發用 `.dev.vars`（已 gitignore）：

```
WORKER_INGEST_SECRET=你的本機密鑰
```

### 3. 本機驗證（不需要 Cloudflare 帳號）

```bash
npm install
npm run d1:schema    # 套用 schema 到本地 D1
npm run dev          # http://127.0.0.1:8799
```

### 4. 部署

```bash
npm run deploy
```

### 5. Python 端寫入 D1

`run_daily.py` 會自動 dual-write，但要求環境變數：

```bash
export WORKER_BASE_URL=https://<worker>.workers.dev
export WORKER_INGEST_SECRET=<同上>
```

未設定時會印 `D1 SKIP: no transport configured`，只寫本地 JSON，不影響其他功能。

## API

| 路由 | 說明 |
|---|---|
| `GET /` | 深色 tabbed UI（snapshot） |
| `GET /api/meetings` | 所有 meeting，含場次數／已完賽數 |
| `GET /api/race?race_id=` | 賽事 + runners + 賠率時序 + 賽果 |
| `GET /api/report?meeting_id=` | 賽後報告（省略則取最新） |
| `GET /api/history?horse=&jockey=&min_drop=` | 歷史 runners + 異動 + 名次 + ROI（至少要一個 filter） |
| `GET /api/backtest?min_drop=&max_odds=` | 平注策略回測 |
| `POST /api/ingest` | 批次寫入（需 `Authorization: Bearer <secret>`） |

## 水位定義

`diff = 馬會水位 − 外圍水位`；`>= +0.05` 高水、`<= -0.05` 低水、其餘近水。
`report_high_water.py` 只列 `|diff| >= 0.10` 的顯著場次。

## 已知限制

- 香港賽馬會的足球盤口，`meeting_id = <比賽日期>_<聯賽代碼>`；非 ASCII 聯賽名會用 `L<hash>` 形式避免不同聯賽撞名。
- 賠率時序（sparkline／異動）需要至少兩次 `run_daily.py`；首次執行只有一個點。
- `fetch_and_build.py` 為**已棄用**的早期單體版本，保留只作歷史參考。
