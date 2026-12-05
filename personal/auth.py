"""Shared-secret session helpers. No default password is built in."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time


def check_password(given: str | None, expected: str | None) -> bool:
    if not expected:
        return False
    given_hash = hashlib.sha256((given or "").encode("utf-8")).digest()
    expected_hash = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(given_hash, expected_hash)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def cookie_value(header: str | None) -> str | None:
    if not header:
        return None
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "psession" and value:
            return value
    return None


def session_cookie(token: str, *, secure: bool) -> str:
    pieces = [
        f"psession={token}",
        "HttpOnly",
        "SameSite=Lax",
        "Path=/",
        "Max-Age=43200",
    ]
    if secure:
        pieces.append("Secure")
    return "; ".join(pieces)


def clear_cookie() -> str:
    return "psession=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"


def password_from_env() -> str | None:
    value = os.environ.get("PERSONAL_SITE_PASSWORD")
    if value is None or value.strip() == "":
        return None
    return value


def fresh_expiry(now: float | None = None) -> float:
    return (now if now is not None else time.time()) + 12 * 60 * 60
