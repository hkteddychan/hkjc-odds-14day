# alert-on-failure

`Daily refresh` 失敗嗰陣自動喺 `hkteddychan/IamTeddy` 開 alert issue（#9），等靜默失敗
有人睇到。同日重複失敗只會喺已開嘅 issue 留言，唔開新單。

## Sub-features

- `alert-issue-opened`——refresh job 失敗嗰陣，IamTeddy 出現 `[alert] hkjc-odds-14day daily-refresh failed <YYYY-MM-DD>` issue
- `alert-same-day-dedup`——同日再失敗唔開新單，只留言
- `alert-run-link`——alert issue 內文有失敗 run 嘅連結

## How to get to it (user POV)

- 用戶唔會主動去呢個 feature：佢係 refresh 失敗嗰陣先出現。
- 睇返：IamTeddy issues 搜尋 `daily-refresh failed`；alert issue 內文有 run 連結＋可能原因（#10）。

## Driving it with `verification/hkjc_odds14day.py`

Preconditions:

- 呢個 feature 唔可以直接 drive：觸發佢要整壞一次 refresh，而我哋唔會為咗驗證整壞 production refresh。

Driving（歷史證據，唔係 live drive）：

- `gh api "search/issues?q=repo:hkteddychan/IamTeddy+is:issue+in:title+daily-refresh+failed"`——觀察：搵到已閂嘅 IamTeddy #369 `[alert] hkjc-odds-14day daily-refresh failed 2026-12-07`（2026-12-07T12:50:03Z 開出），即係 2026-12-07 嗰次 refresh 失敗真係觸發咗 alert。
- Workflow 入面嘅實現：`alert-on-failure` job（`needs: refresh`，`if: failure()`），要 `IAMTEDDY_ALERT_TOKEN` secret；無 secret 嗰陣 job 會以 exit 1 失敗並印 `IAMTEDDY_ALERT_TOKEN secret is not set`。
- 同日 dedup 係用 search `in:title "daily-refresh failed <today>"` 再決定開單定留言。

## Gotchas

- 呢個 feature 喺本 skill 入面標記為 **verified-by-history，唔係 live-driven**：有真實觸發紀錄（#369），但交貨嗰次 live run 冇（亦唔應該）特登整壞 refresh 去觸發佢。唔准將佢報成 live drive 過。
- 如果 `IAMTEDDY_ALERT_TOKEN` 未設，alert job 本身會失敗——refresh 失敗嗰陣先會發現；定期檢查呢個 secret 存在與否係維持呢個 feature 嘅一部分。
- Alert issue 閂咗唔等於 refresh 修好咗：閂單同修復係兩回事，驗證嗰陣要對返之後嘅 refresh run 狀態。
