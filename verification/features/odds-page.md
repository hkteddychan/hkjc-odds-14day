# odds-page

賠率頁：Worker root serve 嘅 tabbed UI（snapshot）＋ GitHub Pages 靜態頁係同一份內容
（`generate_site.py` 產生 `index.html`＋`src/snapshot.js`）。6 個 tab：即時賠率、異動雷達、
賽後報告、讓球盤對比、14 日檢視、歷史與回測。

## Sub-features

- `odds-worker-root`——`GET /` 200，頁面有 6 個 tab＋當日賠率內容
- `odds-pages`——Pages URL 200，內容同 Worker root 一致（同一份生成輸出）
- `odds-tabs-static`——第 1–5 個 tab 完全靜態可用，唔使 Worker＋KV
- `odds-history-api`——第 6 個 tab 打 `/api/history` 與 `/api/backtest`（要 Worker＋KV）

## How to get to it (user POV)

- Worker：`https://hkjc-odds-14day.teddy-spot.workers.dev/`
- Pages：`https://hkteddychan.github.io/hkjc-odds-14day/`
- 舊連結 `terminal.html` 會轉址去 `index.html`。

## Driving it with `verification/hkjc_odds14day.py` + curl

Preconditions:

- doctor 三個端點 200（`python verification/hkjc_odds14day.py doctor`）。

Driving:

- `curl -s -o /dev/null -w "%{http_code}" https://hkjc-odds-14day.teddy-spot.workers.dev/`——觀察：`200`。
- `curl -s https://hkjc-odds-14day.teddy-spot.workers.dev/ | grep -o "<title>[^<]*</title>"`——觀察：見到 `賽馬雷達 · 足智彩盤口情報`。
- `curl -s -o /dev/null -w "%{http_code}" https://hkteddychan.github.io/hkjc-odds-14day/`——觀察：`200`。
- `curl -s https://hkjc-odds-14day.teddy-spot.workers.dev/api/meetings | head -c 200`——觀察：Worker API 有回應（第 6 個 tab 嘅數據來源）。
  - 無 KV 數據嗰陣 `/api/history` 會話「未能連線」而唔係爆——呢個係預期行為，見 Gotchas。

## Gotchas

- `index.html` 內嵌成份 Tabler CSS，檔案約 800KB；curl 下載慢唔等於壞，睇 status code 先。
- 第 6 個 tab（歷史與回測）要 Worker＋KV 先有數據；無 Worker 嗰陣頁面顯示「未能連線」，唔係 fail。
- Worker `/` 係 snapshot（`src/snapshot.js`），由 `generate_site.py` 產生；refresh 完要等新 snapshot deploy 先見到新數據——Pages 嗰邊就即時（commit 去 main 即更新）。
- 唔好用 `terminal.html` 做 proof：佢只係轉址，真正內容喺 `index.html`／`/`。
