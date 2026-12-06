"""Local notebooks. Watchlist and stake notes never leave this machine."""
from __future__ import annotations

import json
import os
from pathlib import Path


def private_dir(root: Path) -> Path:
    override = os.environ.get("PERSONAL_PRIVATE_DIR")
    path = Path(override) if override else Path(root) / "personal" / "data" / "private"
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
