"""Verification skill for hkteddychan/hkjc-odds-14day (Cloudflare Worker).

驗證 Worker 部署健康：GET hkjc-odds-14day.teddy-spot.workers.dev/health，
期望回傳 HTTP 200，body "ok"。

用法：
    python verification/hkjc_odds14day.py
"""

from __future__ import annotations

import sys
import urllib.request
from typing import Iterable, Optional

ENDPOINTS: tuple[str, ...] = (
    "https://hkjc-odds-14day.teddy-spot.workers.dev/health",
)


def check(endpoint: str, timeout: float = 15.0) -> Optional[str]:
    try:
        req = urllib.request.Request(
            endpoint,
            headers={"User-Agent": "Mozilla/5.0 (compatible; HermesWorker/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            body = resp.read(120)
            if status != 200:
                return f"{endpoint}: HTTP {status}"
            if b"ok" not in body.lower():
                return f"{endpoint}: unexpected body {body!r}"
    except Exception as exc:
        return f"{endpoint}: {exc}"
    return None


def main(endpoints: Iterable[str] = ENDPOINTS) -> int:
    failures = 0
    for ep in endpoints:
        err = check(ep)
        if err:
            print(f"FAIL {err}")
            failures += 1
        else:
            print(f"OK {ep} -> 200 (ok)")
    if failures:
        print(f"{failures} check(s) failed")
        return 1
    print("hkjc-odds-14day Worker healthy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
