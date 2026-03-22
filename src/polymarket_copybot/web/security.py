from __future__ import annotations

import hashlib
import hmac
import time
from typing import Final

from fastapi import HTTPException, Request, status

SESSION_COOKIE: Final[str] = "pmcb_session"
SESSION_TTL_SECONDS: Final[int] = 60 * 60 * 12


def _sign_payload(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def build_session_token(secret: str, subject: str = "admin") -> str:
    expires = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{subject}:{expires}"
    signature = _sign_payload(secret, payload)
    return f"{payload}:{signature}"


def validate_session_token(secret: str, token: str | None) -> bool:
    if not secret or not token:
        return False
    try:
        subject, expires_raw, signature = token.split(":", 2)
    except ValueError:
        return False
    payload = f"{subject}:{expires_raw}"
    expected = _sign_payload(secret, payload)
    if not hmac.compare_digest(signature, expected):
        return False
    try:
        expires = int(expires_raw)
    except ValueError:
        return False
    return expires >= int(time.time())


def is_api_request(request: Request) -> bool:
    return request.url.path.startswith("/api/")


def is_authenticated(request: Request, auth_disabled: bool, session_secret: str, api_key: str) -> bool:
    if auth_disabled:
        return True
    if is_api_request(request):
        header_key = request.headers.get("x-admin-api-key", "")
        return bool(api_key) and hmac.compare_digest(header_key, api_key)
    cookie_value = request.cookies.get(SESSION_COOKIE)
    return validate_session_token(session_secret, cookie_value)


def ensure_authenticated(request: Request, auth_disabled: bool, session_secret: str, api_key: str) -> None:
    if is_authenticated(request, auth_disabled, session_secret, api_key):
        return
    if is_api_request(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Admin-API-Key",
        )
    raise HTTPException(
        status_code=status.HTTP_303_SEE_OTHER,
        detail="Authentication required",
        headers={"Location": "/login"},
    )
