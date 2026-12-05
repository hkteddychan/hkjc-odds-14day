"""Guard the personal worker deploy so it cannot target the live worker.

The namespace id is read from PERSONAL_KV_NAMESPACE_ID at deploy time and
written only to gitignored wrangler.personal.local.toml in the repo root.
Wrangler resolves main and the assets directory relative to the config file,
so a config under /tmp cannot see src/personal_worker.js. The local file is
not committed.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from personal.build import repo_root
from personal.publish import LIVE_WORKER_NAME, live_kv_ids, scrub

PLACEHOLDER = "REPLACE_WITH_PERSONAL_KV_NAMESPACE_ID"
HEX32 = re.compile(r"^[0-9a-fA-F]{32}$")
LOCAL_CONFIG = "wrangler.personal.local.toml"


def _assignment(text: str, key: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        if name.strip() == key:
            return value.strip().strip('"').strip("'")
    return None


def problems(personal_text: str, live_text: str) -> list[str]:
    issues = []
    name = _assignment(personal_text, "name")
    main = _assignment(personal_text, "main")
    if name != "hkjc-personal-preview":
        issues.append("wrangler.personal.toml 的 name 必須係 hkjc-personal-preview。")
    if name == LIVE_WORKER_NAME:
        issues.append("拒絕部署到 live worker hkjc-odds-14day。")
    if main != "src/personal_worker.js":
        issues.append("個人 worker 的 main 必須係 src/personal_worker.js。")
    if _assignment(live_text, "main") != "src/worker_kv.js":
        issues.append("live wrangler.toml 的 main 被改過，停止。")
    if _assignment(live_text, "name") != LIVE_WORKER_NAME:
        issues.append("live wrangler.toml 的 name 被改過，停止。")
    if PLACEHOLDER not in personal_text:
        issues.append("wrangler.personal.toml 不應寫入真實 KV id，請保留佔位符。")
    live_ids = live_kv_ids(live_text)
    for found in live_kv_ids(personal_text):
        if found in live_ids:
            issues.append("wrangler.personal.toml 用了 live KV id，拒絕。")
    return issues


def render_config(personal_text: str, namespace_id: str, live_text: str) -> str:
    issues = problems(personal_text, live_text)
    if issues:
        raise RuntimeError(" ".join(issues))
    if not HEX32.fullmatch(namespace_id or ""):
        raise RuntimeError("PERSONAL_KV_NAMESPACE_ID 必須係 32 位十六進制，而且不要寫入 repo。")
    if namespace_id.lower() in {item.lower() for item in live_kv_ids(live_text)}:
        raise RuntimeError("拒絕把個人站綁到 live KV。")
    return personal_text.replace(PLACEHOLDER, namespace_id)


def local_config_path(root: Path) -> Path:
    """Config must sit in the repo root so ./src and ./personal/static resolve."""
    path = (Path(root) / LOCAL_CONFIG).resolve()
    if path.name != LOCAL_CONFIG or path.parent != Path(root).resolve():
        raise RuntimeError("個人設定必須放在 repo 根目錄的 wrangler.personal.local.toml。")
    return path


def write_local_config(root: Path, rendered: str) -> Path:
    path = local_config_path(root)
    if not (path.parent / "src" / "personal_worker.js").is_file():
        raise RuntimeError("repo 根目錄搵唔到 src/personal_worker.js，停止寫入設定。")
    path.write_text(rendered, encoding="utf-8")
    return path


def _rendered_config() -> tuple[Path, Path]:
    root = repo_root()
    personal_text = (root / "wrangler.personal.toml").read_text(encoding="utf-8")
    live_text = (root / "wrangler.toml").read_text(encoding="utf-8")
    namespace = os.environ.get("PERSONAL_KV_NAMESPACE_ID", "").strip()
    if not namespace:
        raise RuntimeError("請設定 PERSONAL_KV_NAMESPACE_ID。不要把 id 寫入 repo 或 wrangler.personal.toml。")
    rendered = render_config(personal_text, namespace, live_text)
    if _assignment(rendered, "PERSONAL_SITE_PASSWORD"):
        raise RuntimeError("拒絕：密碼不可以寫在 wrangler 設定。請用 python3 -m personal secret。")
    return root, write_local_config(root, rendered)


def deploy(argv: list[str] | None = None) -> int:
    del argv
    try:
        root, config_path = _rendered_config()
    except RuntimeError as exc:
        print(scrub(str(exc)), file=sys.stderr)
        return 2
    command = ["npx", "wrangler", "deploy", "--config", str(config_path)]
    # Inherit the terminal. Wrangler may print the namespace id; do not paste that log.
    return subprocess.run(command, cwd=root).returncode


def put_password_secret() -> int:
    """Prompt for PERSONAL_SITE_PASSWORD against the personal worker only."""
    try:
        root, config_path = _rendered_config()
    except RuntimeError as exc:
        print(scrub(str(exc)), file=sys.stderr)
        return 2
    command = [
        "npx", "wrangler", "secret", "put", "PERSONAL_SITE_PASSWORD",
        "--config", str(config_path),
    ]
    # Inherit the terminal so wrangler can prompt. Do not pass the password on argv.
    return subprocess.run(command, cwd=root).returncode


if __name__ == "__main__":
    raise SystemExit(deploy())
