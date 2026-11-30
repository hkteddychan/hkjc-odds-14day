# 馬會足智彩高低水對比（14 日測試）

公開頁：[https://hkteddychan.github.io/hkjc-odds-14day/](https://hkteddychan.github.io/hkjc-odds-14day/)

每日更新的靜態頁，比較香港馬會讓球盤與同一盤口外圍亞洲盤水位。語言為繁體中文（香港）。資料時間以香港時間標示。本頁只做盤口對比，不是投注建議或派彩保證。

資料來源為公開路徑：馬會 GraphQL（`https://info.cld.hkjc.com/graphql/base/`）及 [Tipsme](https://tipsme.hk/) 公開頁。

- `index.html`：GitHub Pages 使用的公開頁
- `comparisons.json`：當日對比數據
- `fetch_and_build.py`、`generate_site.py`：每日更新腳本
- `src/worker.js`、`wrangler.toml`：Worker 草稿（本站以 GitHub Pages 上線，無需花費）
