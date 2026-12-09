# VERIFICATION — hkjc-odds-14day Worker

## Goal
驗證 Cloudflare Workers 佈署健康：`hkjc-odds-14day.teddy-spot.workers.dev/health` 回 200，body "ok"。

## 檢查項
- `verification/hkjc_odds14day.py`：GET health endpoint，驗證 HTTP 200 與 body "ok"。

## 如何執行
```bash
python verification/hkjc_odds14day.py
```

## 預期輸出
```
OK https://hkjc-odds-14day.teddy-spot.workers.dev/health -> 200 (ok)
hkjc-odds-14day Worker healthy
```

## 與 CI
每日 30 分鐘 Cron 執行；失敗於 Telegram Debug topic (72608) 發出 BLOCKED。
```