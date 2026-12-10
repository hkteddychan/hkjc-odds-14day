# Feature map — hkjc-odds-14day

Index of user-facing features, each verified by driving the real product
(Worker + Pages + daily-refresh workflow). One file per feature; every file
has the same four H2s in the same order.

| File | Feature | Entry points |
|---|---|---|
| `daily-refresh.md` | 每日 refresh：dispatch、成功、新鮮度、commit-back | Actions → Daily refresh → Run workflow；每日 12:00 HKT 定時 |
| `odds-page.md` | 賠率頁：Worker root＋Pages，6 個 tab | `hkjc-odds-14day.teddy-spot.workers.dev/`、Pages URL |
| `alert-on-failure.md` | 失敗告警（#9）：IamTeddy 開 alert issue，同日 dedup | refresh job 失敗嗰陣自動觸發 |

## Baseline preconditions

- Worker／Pages 喺線（doctor 三個端點 200）；唔喺線就先 doctor，唔好直接 drive。
- `drive` 要 `GH_TOKEN`（actions:write）；`doctor`／`evidence` 無 token 都得。
- 每個 recipe 由 baseline state 開始：先跑 `python verification/hkjc_odds14day.py doctor`，記低 before-state（HEAD、`generated_at`）。

## Driving conventions

- Harness 係 `verification/hkjc_odds14day.py`（stdlib only）＋ GitHub API；command 當 literal。
- 每個用戶動作配對確實 command＋可觀察結果；唔用座標、唔用 tab order。
- 證明要捉動作＋結果狀態，唔係淨係最後一個畫面；mutation（refresh 寫咗數據）要用 read-only second view 確認（重讀 `fetch-meta.json`＋HEAD 對照）。

## Proof and skip reporting

- UI proof＝URL＋HTTP status＋關鍵內容標記（例如頁面 title／tab 名）；CLI proof＝command＋stdout＋exit code；mutation proof＝before／after diff（HEAD、`generated_at`）。
- 每個 artifact 記低 feature ID＋entry point。
- Unreachable path 要報嘗試過嘅 command＋未滿足嘅 precondition；**唔准將一個 skip 咗嘅 entry point 報成經另一條路驗證咗**。
- 一個從來無執行過嘅 skill 係 draft，唔係 deliverable：交貨前最少要 drive 一個 feature 全程（launch → doctor → drive → evidence → cleanup），並確認 cleanup 之後證據仲喺度。
