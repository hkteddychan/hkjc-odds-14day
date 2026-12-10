"""Verification skill driver for hkteddychan/hkjc-odds-14day (poteto-style).

The "app" is the scraper + Pages output: a Cloudflare Worker serving the
odds UI, a GitHub Pages static page, and the daily-refresh GitHub Actions
workflow that rebuilds both. There is no local server to start, so:

- Launch:   establish the before-state (HEAD, last refresh run, data dates).
- Doctor:   read-only health + freshness checks. Never drive without it.
- Drive:     dispatch one real daily refresh, poll it to completion, then
             re-run Doctor and diff before/after data.
- Evidence:  print the paste-ready proof block (live URL + HKT time +
             result) for the PR body and DONE_VERIFIED.
- Cleanup:   verify nothing stray was left behind and the evidence survived.
             This driver starts no processes and writes no files unless
             --out is given; cleanup never deletes evidence.

Usage:
    python verification/hkjc_odds14day.py [doctor|launch|drive|evidence|cleanup] [--dry-run] [--out FILE]
    python verification/hkjc_odds14day.py            # doctor (backwards compatible)

Drive needs a token with actions:write on this repo (GH_TOKEN or
GITHUB_TOKEN). Doctor works without one (public repo, unauthenticated
API reads) but is subject to the 60/hr unauthenticated rate limit.

Exit code: 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

REPO = "hkteddychan/hkjc-odds-14day"
WORKER_BASE = "https://hkjc-odds-14day.teddy-spot.workers.dev"
PAGES_URL = "https://hkteddychan.github.io/hkjc-odds-14day/"
WORKFLOW = "daily-refresh.yml"
API = "https://api.github.com"
RAW_MAIN = f"https://raw.githubusercontent.com/{REPO}/main"

# Daily cadence is 24h; scheduled runs were observed up to ~11h late
# (2026-12-05 12:52 UTC, 12-06 12:52 UTC, 12-07 14:38 UTC, 12-08 15:09 UTC
# against a 04:00 UTC cron), so 36h = 24h cadence + 12h slack. Older than
# that, the data is STALE even if every endpoint still answers 200.
FRESHNESS_MAX_HOURS = 36

ENDPOINTS: tuple[str, ...] = (
    f"{WORKER_BASE}/health",
    WORKER_BASE + "/",
    PAGES_URL,
)

HKT = timezone(timedelta(hours=8))


def now_hkt() -> datetime:
    return datetime.now(HKT)


def fmt_hkt(dt: datetime) -> str:
    return dt.astimezone(HKT).strftime("%Y-%m-%d %H:%M HKT")


def parse_generated_at_hkt(text: str) -> Optional[datetime]:
    """Parse '2026-12-08 23:09:30（香港時間）' as an HKT datetime."""
    try:
        return datetime.strptime(text.strip()[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=HKT)
    except (ValueError, AttributeError):
        return None


def http_get(url: str, timeout: float = 30.0) -> tuple[Optional[int], bytes, str]:
    """Return (status, body, error). Status None means transport failure.

    Robustness notes (observed live 2026-12-10): plain urllib reads through
    this sandbox's egress proxy intermittently hit IncompleteRead (server
    closed early, status already 200) and one-off timeouts on
    raw.githubusercontent.com, while curl to the same URLs returned 200.
    So: ask for identity encoding, keep the partial body on IncompleteRead
    (status is what the checks need; /health's "ok" is in the first bytes),
    and retry a transport failure once.
    """
    import http.client

    last_err = ""
    for _ in range(2):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "hkjc-verify/1.0",
                              "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                try:
                    body = resp.read(1_000_000)
                except http.client.IncompleteRead as exc:
                    body = exc.partial
                return resp.status, body, ""
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(1_000_000)
            except http.client.IncompleteRead as exc2:
                body = exc2.partial
            except Exception:  # noqa: BLE001
                body = b""
            return exc.code, body, ""
        except Exception as exc:  # noqa: BLE001 - retry once, then report
            last_err = str(exc)
            time.sleep(2)
    return None, b"", last_err


def gh_token() -> Optional[str]:
    import os

    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or None


def gh_api(path: str, token: Optional[str], method: str = "GET",
           payload: Optional[dict] = None) -> tuple[int, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.load(exc)
        except Exception:  # noqa: BLE001
            return exc.code, {"message": str(exc)}


def check(endpoint: str, timeout: float = 15.0) -> Optional[str]:
    """Legacy single-endpoint health check. None means OK."""
    status, body, err = http_get(endpoint, timeout)
    if status is None:
        return f"{endpoint}: {err}"
    if status != 200:
        return f"{endpoint}: HTTP {status}"
    if endpoint.endswith("/health") and b"ok" not in body.lower():
        return f"{endpoint}: unexpected body {body[:120]!r}"
    return None


# ---------------------------------------------------------------- Doctor

def doctor(token: Optional[str] = None) -> tuple[list[dict], bool]:
    """Read-only checks. Returns (results, all_ok). Each result is a dict
    with keys: id, ok, detail."""
    results: list[dict] = []

    for ep in ENDPOINTS:
        err = check(ep)
        results.append({
            "id": f"endpoint:{ep}",
            "ok": err is None,
            "detail": "200" + (" (ok)" if ep.endswith("/health") else "")
                      if err is None else err,
        })

    # Last daily-refresh run (read-only API).
    status, runs = gh_api(
        f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?per_page=1", token)
    if status == 200 and runs.get("workflow_runs"):
        run = runs["workflow_runs"][0]
        ok = run["status"] == "completed" and run["conclusion"] == "success"
        results.append({
            "id": "daily-refresh:last-run",
            "ok": ok,
            "detail": f"run {run['id']} {run['status']}/{run['conclusion']} "
                      f"created {run['created_at']} ({run['event']}) "
                      f"{run['html_url']}",
            "run_id": run["id"],
            "run_url": run["html_url"],
        })
    else:
        results.append({
            "id": "daily-refresh:last-run",
            "ok": False,
            "detail": f"GitHub API HTTP {status}: {str(runs)[:200]}",
        })

    # Data freshness: fetch-meta.json generated_at_hkt on main.
    status, body, err = http_get(f"{RAW_MAIN}/fetch-meta.json")
    generated: Optional[datetime] = None
    if status == 200:
        try:
            generated = parse_generated_at_hkt(json.loads(body)["generated_at_hkt"])
        except (KeyError, ValueError, TypeError):
            generated = None
    if generated is None:
        results.append({
            "id": "freshness:fetch-meta",
            "ok": False,
            "detail": f"could not read generated_at_hkt from main "
                      f"(HTTP {status} {err})",
        })
    else:
        age_h = (now_hkt() - generated).total_seconds() / 3600
        results.append({
            "id": "freshness:fetch-meta",
            "ok": age_h <= FRESHNESS_MAX_HOURS,
            "detail": f"generated {generated.strftime('%Y-%m-%d %H:%M')} HKT, "
                      f"age {age_h:.1f}h (max {FRESHNESS_MAX_HOURS}h)",
            "generated_at": generated.strftime("%Y-%m-%d %H:%M:%S"),
            "age_hours": round(age_h, 1),
        })

    # Second freshness signal: latest_report.json generated_at.
    status, body, err = http_get(f"{RAW_MAIN}/latest_report.json")
    report_at: Optional[datetime] = None
    if status == 200:
        try:
            raw = json.loads(body)["summary"]["generated_at"]
            report_at = datetime.fromisoformat(raw)
        except (KeyError, ValueError, TypeError):
            report_at = None
    if report_at is not None:
        age_h = (now_hkt() - report_at).total_seconds() / 3600
        results.append({
            "id": "freshness:latest-report",
            "ok": age_h <= FRESHNESS_MAX_HOURS,
            "detail": f"generated {report_at.strftime('%Y-%m-%d %H:%M %z')}, "
                      f"age {age_h:.1f}h (max {FRESHNESS_MAX_HOURS}h)",
        })
    else:
        results.append({
            "id": "freshness:latest-report",
            "ok": False,
            "detail": f"could not read latest_report.json (HTTP {status} {err})",
        })

    return results, all(r["ok"] for r in results)


def print_results(results: Iterable[dict]) -> None:
    for r in results:
        print(f"{'OK  ' if r['ok'] else 'FAIL'} {r['id']}: {r['detail']}")


# ---------------------------------------------------------------- Launch

def launch_snapshot(token: Optional[str] = None) -> dict:
    """Before-state: main HEAD + last run + data dates. No servers started:
    this app is live Worker + Pages + Actions, so launch records state."""
    status, commit = gh_api(f"/repos/{REPO}/commits/main", token)
    head = commit.get("sha", "")[:7] if status == 200 else f"API-{status}"
    results, _ = doctor(token)
    snap = {
        "at_hkt": fmt_hkt(now_hkt()),
        "head": head,
        "checks": results,
    }
    for r in results:
        if r["id"] == "daily-refresh:last-run":
            snap["last_run_id"] = r.get("run_id")
            snap["last_run_url"] = r.get("run_url")
        if r["id"] == "freshness:fetch-meta":
            snap["generated_at"] = r.get("generated_at")
            snap["age_hours"] = r.get("age_hours")
    return snap


# ----------------------------------------------------------------- Drive

def drive(token: Optional[str], dry_run: bool = False) -> int:
    """Dispatch one real refresh, poll to completion, re-doctor, diff."""
    if dry_run:
        print("DRY-RUN: would POST workflow_dispatch "
              f"({WORKFLOW}, ref main), poll up to 15 min, then re-doctor.")
        print("DRY-RUN: nothing dispatched, no state changed.")
        return 0
    if not token:
        print("FAIL drive needs GH_TOKEN/GITHUB_TOKEN (actions:write).")
        return 1

    before = launch_snapshot(token)
    print(f"BEFORE head={before['head']} generated_at="
          f"{before.get('generated_at')} age={before.get('age_hours')}h")

    # Timestamp taken before the POST (minus a margin for clock skew):
    # the new run can be created before the 204 comes back.
    dispatched_at = now_hkt() - timedelta(seconds=60)
    status, _ = gh_api(
        f"/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches",
        token, method="POST", payload={"ref": "main"})
    if status != 204:
        print(f"FAIL dispatch returned HTTP {status}")
        return 1
    print(f"OK dispatched daily-refresh at {fmt_hkt(now_hkt())}")

    # Poll for the new workflow_dispatch run created after dispatch.
    run: Optional[dict] = None
    deadline = time.time() + 15 * 60
    while time.time() < deadline:
        time.sleep(30)
        status, runs = gh_api(
            f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?per_page=5", token)
        if status != 200:
            continue
        for cand in runs.get("workflow_runs", []):
            created = datetime.fromisoformat(
                cand["created_at"].replace("Z", "+00:00"))
            if (cand["event"] == "workflow_dispatch"
                    and created > dispatched_at
                    and cand["id"] != before.get("last_run_id")):
                run = cand
                break
        if run is None:
            continue
        print(f"... run {run['id']} {run['status']}")
        if run["status"] == "completed":
            break
        run = None

    if run is None:
        print("FAIL no completed dispatch run observed within 15 min")
        return 1
    print(f"RUN {run['id']} {run['status']}/{run['conclusion']} {run['html_url']}")

    after = launch_snapshot(token)
    print(f"AFTER  head={after['head']} generated_at="
          f"{after.get('generated_at')} age={after.get('age_hours')}h")
    results, ok = doctor(token)
    print_results(results)
    drive_ok = run["conclusion"] == "success" and ok
    print(f"DIFF head {before['head']} -> {after['head']}; "
          f"generated_at {before.get('generated_at')} -> "
          f"{after.get('generated_at')}")
    print("DRIVE " + ("PASS" if drive_ok else "FAIL"))
    return 0 if drive_ok else 1


# -------------------------------------------------------------- Evidence

def evidence_block(token: Optional[str] = None) -> tuple[str, bool]:
    results, ok = doctor(token)
    lines = [f"Evidence (live, {fmt_hkt(now_hkt())}):"]
    for r in results:
        lines.append(f"- {r['id']}: {'PASS' if r['ok'] else 'FAIL'} — {r['detail']}")
    return "\n".join(lines), ok


# --------------------------------------------------------------- Cleanup

def cleanup(out: Optional[str] = None) -> int:
    """Nothing to tear down: no processes, no servers, no scratch state.
    The only artifact is the evidence (--out file or the printed block),
    which must survive cleanup — verify it still exists."""
    if out:
        import os

        if not os.path.exists(out):
            print(f"FAIL cleanup ate the evidence: {out} missing")
            return 1
        print(f"OK evidence still at {out} after cleanup")
    print("OK cleanup: no instances started, nothing stray left behind")
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", default="doctor",
                        choices=["doctor", "launch", "drive", "evidence", "cleanup"])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", default=None, help="write JSON evidence here")
    args = parser.parse_args(argv)
    token = gh_token()

    if args.command == "doctor":
        results, ok = doctor(token)
        print_results(results)
        print("doctor " + ("PASS" if ok else "FAIL"))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump({"at_hkt": fmt_hkt(now_hkt()), "checks": results,
                           "ok": ok}, fh, indent=2, ensure_ascii=False)
        return 0 if ok else 1

    if args.command == "launch":
        snap = launch_snapshot(token)
        print(json.dumps(snap, indent=2, ensure_ascii=False))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(snap, fh, indent=2, ensure_ascii=False)
        return 0

    if args.command == "drive":
        return drive(token, dry_run=args.dry_run)

    if args.command == "evidence":
        block, ok = evidence_block(token)
        print(block)
        return 0 if ok else 1

    return cleanup(args.out)


if __name__ == "__main__":
    sys.exit(main())
