# VERIFICATION — hkjc-odds-14day（poteto 式 verification skill）

> 呢個 skill 係「駕駛＋證明」：agent 做完嘢要自己跑真產品攞證據，唔係貼句說話就算。
> 舊版只係 health check（Worker `/health` 200）；呢版補返 daily refresh 成功＋數據新鮮。

## 呢個「app」係咩

- **Surface：** Cloudflare Worker（`hkjc-odds-14day.teddy-spot.workers.dev`，serve 賠率 UI＋`/api/*`）＋ GitHub Pages 靜態頁（`hkteddychan.github.io/hkjc-odds-14day/`）＋每日跑一次嘅 `Daily refresh` GitHub Actions workflow（`.github/workflows/daily-refresh.yml`）。
- **數據流：** `run_daily.py` 抓馬會＋Tipsme → `comparisons.json`／`odds_history.json`／`fetch-meta.json` → `post_race_report.py` → `generate_site.py` → commit 返 main；有 `WORKER_BASE_URL`／`WORKER_INGEST_SECRET` 嗰陣先同步 KV，否則只寫本地 JSON（workflow 會印 `D1 SKIP`，頁面照樣更新）。

## Live 驗證定義（Done 嘅意思）

一次 live 驗證要全部 PASS：

1. **Worker 健康：** `GET /health` 200＋body 有 `ok`；`GET /` 200。
2. **Pages 健康：** `GET https://hkteddychan.github.io/hkjc-odds-14day/` 200。
3. **Daily refresh 成功：** 對上一次 `daily-refresh.yml` run 係 `completed/success`。
4. **數據新鮮：** main 嘅 `fetch-meta.json` 入面 `generated_at_hkt` 距今 ≤ **36 小時**（每日 cadence 24h＋定時 run 實測最多遲 ~11h，所以 36h；舊過就係 STALE，就算三個端點全部 200 都唔算驗證過）。`latest_report.json` 嘅 `generated_at` 係第二個信號，同樣 ≤36h。

## 證據格式（統一）

每次驗證貼以下格式，PR 內文第三行＋`DONE_VERIFIED` 都用佢：

```
Evidence (live, <YYYY-MM-DD HH:MM> HKT):
- Worker /health: 200 ok — https://hkjc-odds-14day.teddy-spot.workers.dev/health
- Worker /: 200 — https://hkjc-odds-14day.teddy-spot.workers.dev/
- Pages: 200 — https://hkteddychan.github.io/hkjc-odds-14day/
- Daily refresh: run <id> success — https://github.com/hkteddychan/hkjc-odds-14day/actions/runs/<id>
- Data freshness: fetch-meta generated <YYYY-MM-DD HH:MM> HKT, age <X>h — FRESH
```

## Driver：`verification/hkjc_odds14day.py`（stdlib only，唔使裝嘢）

```bash
python verification/hkjc_odds14day.py                 # doctor（預設，向後兼容舊版 health check）
python verification/hkjc_odds14day.py doctor          # 同上：唯讀檢查
python verification/hkjc_odds14day.py launch [--out FILE]
python verification/hkjc_odds14day.py drive [--dry-run]   # 要 GH_TOKEN（actions:write）
python verification/hkjc_odds14day.py evidence
python verification/hkjc_odds14day.py cleanup [--out FILE]
```

### Launch

呢個 app 冇 local server 要起（live Worker＋Pages＋Actions 就係個 app），所以 launch＝記低 before-state：main HEAD、對上一次 refresh run、數據日期。唔會開 process，唔會改任何嘢。

### Doctor（唯讀，drive 之前一定要跑）

- 三個端點 200（見上）。
- 對上一次 daily-refresh run 狀態（GitHub API；無 token 都讀到，public repo）。
- 新鮮度：`fetch-meta.json`＋`latest_report.json`，≤36h 先 PASS。

### Drive

`drive` 會 dispatch 一次真實 refresh（`workflow_dispatch`，ref main），每 30 秒 poll，最多 15 分鐘（workflow 本身 timeout 都係 15 分鐘），完成後再跑一次 doctor＋印 before／after diff（HEAD、`generated_at`）。`--dry-run` 只印計劃，唔 dispatch。注意：workflow 成功嗰陣會以 `github-actions[bot]` 身份直接 commit 去 main——呢個係 workflow 本身設計嘅行為，唔係 driver 額外做嘅嘢。

### Evidence

`evidence` 印上面「證據格式」嗰個 block。`drive` 完成嗰陣都會印。

### Cleanup

Driver 唔開 process、唔起 server、預設唔寫 file，所以 cleanup 無嘢要拆；佢只係驗證：有 `--out` 嗰陣證據檔仲喺度（cleanup 永遠唔食證據）。

## Feature map：`verification/features/`

- `README.md`——index＋baseline preconditions＋driving conventions＋proof／skip 規則。
- `daily-refresh.md`——每日 refresh（dispatch／成功／新鮮度／commit-back）。
- `odds-page.md`——賠率頁（Worker root＋Pages，6 個 tab 概覽）。
- `alert-on-failure.md`——失敗告警（#9：IamTeddy 開 alert issue，同日 dedup）。

每個 feature 檔固定四個 H2，順序唔變：`Sub-features`／`How to get to it (user POV)`／`Driving it with <harness>`／`Gotchas`。

## 已知限制（寫低，唔好扮唔知）

- 定時 run 實測會遲：04:00 UTC 嘅 cron，2026-12-05 跑 12:52 UTC、12-06 跑 12:52 UTC、12-07 跑 14:38 UTC、12-08 跑 15:09 UTC；2026-12-09 嘅定時 run 更加完全冇出現過（2026-12-10 01:18 HKT 核實）。所以「cron 有冇跑」唔係信號，**新鮮度先係**。
- `drive` 唔可以證明 alert-on-failure：要整壞一次 refresh 先觸發到，唔會為咗驗證而整壞 production refresh。Alert 路徑係用歷史證據驗證：2026-12-07 失敗嗰次真係開咗 IamTeddy #369（已閂）。
- 第 6 個 tab（歷史與回測）要 Worker＋KV 先有數據；無 Worker 嗰陣頁面會顯示「未能連線」，唔係爆咗。
