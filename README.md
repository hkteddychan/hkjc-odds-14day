# 馬會足智彩高低水對比（14 日測試）

公開頁（靜態）：[https://hkteddychan.github.io/hkjc-odds-14day/](https://hkteddychan.github.io/hkjc-odds-14day/)

比較香港馬會足智彩（主客和 HAD / 讓球 HDC / 大細 HIL）與同一盤口的外圍亞洲盤水位，並提供賠率異動雷達、賽後報告與策略回測。語言為繁體中文（香港），所有時間以香港時間（HKT, UTC+8）標示。只作盤口分析，不是投注建議。

資料來源為公開路徑：馬會 GraphQL（`https://info.cld.hkjc.com/graphql/base/`）及 [Tipsme](https://tipsme.hk/) 公開頁。

## 個人分析站

足球同 Polymarket 的個人分析頁在 `personal/`。本機要先設定 `PERSONAL_SITE_PASSWORD`，再執行 `python3 -m personal serve`（預設只聽 `127.0.0.1`）。未登入拿不到賠率或報告。Telegram 只組稿，不會發送。

公開網址用另一個 worker `hkjc-personal-preview`（`wrangler.personal.toml`），不要用 `npm run deploy`。`npm run deploy` 仍然部署 live worker `hkjc-odds-14day`。這個分支不要合入 `main`，因為 GitHub Pages 會公開 main 根目錄。步驟、secret 名稱同自動更新見 `docs/phase1.md`。

## 架構

```
run_daily.py            抓馬會場次/賠率 + 馬會官方賽果 + Tipsme 外圍
  ├─ comparisons.json   當日對比快照（每場一筆，含 HAD/HDC/HIL/外圍共識）
  ├─ odds_history.json  每次抓取追加一輪價位 → 開盤/收市軌跡（聰明錢分析用）
  ├─ raw/               原始 GraphQL 回應（gitignore）
  └─ KV dual-write      有 transport 設定時同步寫入 Cloudflare KV

generate_site.py        重算水位標籤 → 產生頁面
  ├─ index.html         公開頁（Tabler 輕底 UI）
  ├─ terminal.html      轉址去 index.html（舊檔名，方便舊連結）
  ├─ src/snapshot.js    Worker 的 / 路由所用 HTML 快照
  └─ assets/tabler.min.css  Tabler 1.7.4（MIT），生成時 inline 入頁面

post_race_report.py     由官方賽果產生賽後報告 → latest_report.json + reports/<meeting>.json
db_sync.py              comparisons → KV payload，含 ingest transport
src/worker_kv.js        API 層（live）：KV 查詢（meetings/race/report/history/backtest）
src/worker.js           原 D1 版 API 層，保留作參考（部署 token 無 D1 權限，未啟用）
schema.sql              D1 schema（同上，保留作參考）
.github/workflows/daily-refresh.yml  每日 12:00 HKT 自動更新 + 手動 dispatch
```

## 每日更新

每日 12:00 HKT 由 GitHub Actions 自動跑（`.github/workflows/daily-refresh.yml`，可手動 dispatch）：

```bash
python3 run_daily.py --repo-root .   # 抓馬會 + 官方賽果 + Tipsme，寫 comparisons/odds_history
python3 post_race_report.py          # 產生賽後報告（揀已結算場次最多的 meeting）
python3 generate_site.py             # 產生 index.html / terminal.html / src/snapshot.js
python3 report_high_water.py         # 印出 |水位差| >= 0.10 的顯著場次
```

`run_daily.py` 完整跑約 2 分鐘（馬會分 27 個 batch + Tipsme 逐場抓），600 秒前台限制下需放背景執行。本機跑 `generate_site.py` 要設 `ODDS_ROOT` 指向 repo 根目錄。

## 前端（6 個 tab，Tabler 輕底主題）

1. **即時賠率** — 聯賽 pill 篩選、每場 runner 表（主客和 / 隱含概率 / 開盤 / 異動 / 走勢 sparkline）、★ 心水（存 localStorage）。點一行可展開多線賠率圖。
2. **異動雷達** — 跨場次賠率異動排行，可篩「跌幅 >20%」「獨贏 <5倍」「心水」。
3. **賽後報告** — KPI 卡（聰明錢 ROI／大熱倒灶／冷門起飛／已結算場次）+ 繁體中文敘述。未有結算場次時顯示下次更新時間，唔會淨係得 0/0。
4. **讓球盤對比** — 每隊官方亞洲盤（HKJC）與海外盤（Tipsme/Pinnacle）的讓球線，以及高水/低水/近水標籤；平手盤會明示高水屬邊一隊。
5. **14 日檢視** — 已累積嘅賠率快照日數（目標 14 日，2026-11-30 至 2026-12-14），每日一列：場次、快照數、當日最大跌幅。
6. **歷史與回測** — 打 `/api/history` 與 `/api/backtest`（需 Worker + KV）。

第 1–5 頁完全靜態可用；第 6 頁在無 Worker 時會顯示「未能連線」而不會爆。

主題：Tabler 1.7.4（MIT），淺色底（#f8fafc）＋白色卡片，唔用 dark mode。`assets/tabler.min.css` 係 vendored 原檔，`render_ui.py` 生成時 inline 入頁面，所以頁面零外部依賴，GitHub Pages 同 Worker 快照都開到。

## 部署

### Live store：Cloudflare KV（唔係 D1）

部署用嘅 token 有 Workers / Pages / KV / DNS 權限，但無 D1 權限（`/d1/database` → 401），所以 live store 係 KV（`src/worker_kv.js`，binding `ODDS_KV`）。`src/worker.js` 同 `schema.sql` 係原 D1 版，保留作參考；一日未有 D1:Edit 權限都唔好切返去。

### 設定 ingest 密鑰（可選，淨係 KV 同步先要）

```bash
npx wrangler secret put WORKER_INGEST_SECRET
```

本機開發用 `.dev.vars`（已 gitignore）：

```
WORKER_INGEST_SECRET=<redacted>
```

### 本機驗證（不需要 Cloudflare 帳號）

```bash
npm install
npm run dev          # http://127.0.0.1:8799
```

### 部署 Worker

```bash
npm run deploy
```

### Python 端寫入 KV

`run_daily.py` 會自動 dual-write，但要求環境變數：

```bash
export WORKER_BASE_URL=https://<worker>.workers.dev
export WORKER_INGEST_SECRET=<redacted>
```

未設定時會印 `D1 SKIP: no transport configured`，只寫本地 JSON，不影響其他功能。GitHub Actions 嗰邊同理：加 `WORKER_BASE_URL`／`WORKER_INGEST_SECRET` 兩個 repository secrets 先會同步 KV。

## API

| 路由 | 說明 |
|---|---|
| `GET /` | 淺色 tabbed UI（snapshot） |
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
- 外圍比較覆蓋率：只有對得上 Tipsme 公開頁嘅場次先有高低水標籤（2026-12-02：30/64 場）；頁頂會顯示覆蓋率。
- `index.html` 內嵌成份 Tabler CSS，檔案較大（約 800KB），換取零外部依賴；日後可用 purge 再壓細。
