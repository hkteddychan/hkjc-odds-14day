# 馬會足智彩高低水對比（14 日測試）

公開頁：[https://hkteddychan.github.io/hkjc-odds-14day/](https://hkteddychan.github.io/hkjc-odds-14day/)

每日更新的靜態頁，比較香港馬會讓球盤與同一盤口外圍亞洲盤水位。語言為繁體中文（香港）。資料時間以香港時間標示。本頁只做盤口對比，不是投注建議或派彩保證。

資料來源為公開路徑：馬會 GraphQL（`https://info.cld.hkjc.com/graphql/base/`）及 [Tipsme](https://tipsme.hk/) 公開頁。

## 每日更新

```bash
python3 run_daily.py        # 抓馬會 + Tipsme，寫 comparisons.json / fetch-meta.json / raw/
python3 generate_site.py    # 由 raw/ 重算水位標籤，出 index.html + src/worker.js
python3 report_high_water.py  # 印出 |水位差| >= 0.10 的高水／低水場次
```

`run_daily.py` 完整跑約 2 分鐘（馬會分 27 個 batch + Tipsme 逐場抓），在 600 秒前台限制下要放背景執行。

## 檔案

- `index.html`：GitHub Pages 使用的公開頁（由 `generate_site.py` 生成，勿手改）
- `comparisons.json`：當日對比數據（由 `run_daily.py` 寫入，`generate_site.py` 會補上水位標籤）
- `fetch-meta.json`：本次抓取的來源與時間戳
- `run_daily.py`：抓取馬會 GraphQL 與 Tipsme，產生 `comparisons.json`
- `generate_site.py`：讀 `raw/` 重算高水／低水標籤，渲染 HTML 與 Worker
- `report_high_water.py`：從 `comparisons.json` 產生 Telegram 用的文字報告
- `fetch_and_build.py`：**已棄用**（早期單體版本，馬會白名單與 Tipsme 配對邏輯均已失效，保留只作歷史參考）
- `src/worker.js`、`wrangler.toml`：Worker 草稿（本站以 GitHub Pages 上線，無需花費）
- `raw/`：抓取原始回應，已列入 `.gitignore`

## 水位定義

`diff = 馬會水位 − 外圍水位`；`>= +0.05` 高水、`<= -0.05` 低水、其餘近水。
`report_high_water.py` 只列 `|diff| >= 0.10` 的顯著場次。
