# daily-refresh

每日 12:00 HKT 由 GitHub Actions 自動跑（`.github/workflows/daily-refresh.yml`，
cron `0 4 * * *` UTC），亦可以手動 dispatch。跑 `run_daily.py` 抓馬會＋Tipsme，
`post_race_report.py` 產生賽後報告，`generate_site.py` 產生頁面，成功嗰陣
commit 返 main。

## Sub-features

- `refresh-dispatch`——手動 dispatch 一次 refresh，workflow 接受並開始跑
- `refresh-success`——run 以 `completed/success` 完成
- `refresh-freshness`——完成後 `fetch-meta.json` 嘅 `generated_at_hkt` 更新到今次跑嘅時間，age ≤36h
- `refresh-commit-back`——完成後 main 出現 `github-actions[bot]` 嘅 `Daily refresh … UTC` commit

## How to get to it (user POV)

- Actions tab → `Daily refresh` workflow → `Run workflow` → Branch: main → `Run workflow`。
- 定時：每日 12:00 HKT 自動跑，唔使撳。
- 結果睇邊：Actions run 頁（狀態＋log）＋ main 最新 commit（`Daily refresh … UTC`）＋ `fetch-meta.json` 嘅 `generated_at_hkt`。

## Driving it with `verification/hkjc_odds14day.py`

Preconditions:

- `GH_TOKEN` 已設（actions:write）；doctor 三個端點 200。
- 記低 before-state：`python verification/hkjc_odds14day.py launch`

Driving:

- `python verification/hkjc_odds14day.py drive`——dispatch＋poll（每 30 秒，最多 15 分鐘）＋完成後 re-doctor＋before／after diff。
  - 觀察：dispatch 回 204；run 狀態由 queued → in_progress → completed；conclusion `success`。
- `python verification/hkjc_odds14day.py evidence`——印證據 block（run 連結＋新鮮度）。
  - 觀察：`fetch-meta.json` 嘅 `generated_at` 由 before 變成今次跑嘅時間；HEAD 由 before 變成新嘅 `Daily refresh` commit。
- Dry-run 先行：`python verification/hkjc_odds14day.py drive --dry-run`——只印計劃，唔 dispatch。

## Gotchas

- 定時 run 實測會遲 8–11 小時（04:00 UTC cron，12-05 跑 12:52 UTC、12-06 跑 12:52 UTC、12-07 跑 14:38 UTC、12-08 跑 15:09 UTC），2026-12-09 嘅定時 run 更加完全冇出現過。所以「cron 有冇跑」唔係信號，**新鮮度先係**；新鮮度門檻 36h 已經包咗呢個延遲。
- `run_daily.py` 完整跑約 2 分鐘（馬會分 27 個 batch＋Tipsme 逐場抓）；poll 唔好設少過 30 秒，亦唔好因為 2 分鐘未完就判 fail。
- `run_daily.py` 依賴 `/opt/data/hkjc-football-scraper`（workflow 會先 clone；無呢步會 `ModuleNotFoundError: No module named 'hkjc'`，見 #10）。
- 無 `WORKER_BASE_URL`／`WORKER_INGEST_SECRET` 嗰陣 workflow 會印 `D1 SKIP`，只寫本地 JSON，頁面照樣更新——唔好將 `D1 SKIP` 當失敗。
- Workflow 成功嗰陣會直接 commit 去 main（`github-actions[bot]`）；呢個係設計，唔係 driver 副作用。同一時間唔好有第二個人手 dispatch，否則 before／after diff 會對唔返。
