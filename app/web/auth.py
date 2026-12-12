"""HTTP Basic auth for the dashboard and every route (deny by default).

Only PUBLIC_PATHS skip it: a bare liveness probe for the Docker healthcheck.
"""

import os
import secrets
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials

_basic = HTTPBasic(auto_error=False)

PUBLIC_PATHS = frozenset({"/healthz"})
MIN_PASSWORD_LEN = 12
WEAK_PASSWORDS = frozenset({"change_me", "changeme", "password", "admin", "secret"})
# Failed logins allowed per client address inside the window, then 429.
MAX_FAILURES = 5
FAILURE_WINDOW = 300  # seconds
_failures: dict[str, deque] = defaultdict(deque)
_clock = time.monotonic  # tests replace it


def password_problem(pw: str | None) -> str | None:
    """Why a UI_PASSWORD is unacceptable, or None."""
    if not pw:
        return "UI_PASSWORD is not set"
    if pw.strip().lower() in WEAK_PASSWORDS:
        return f"UI_PASSWORD is a well-known default ({pw!r})"
    if len(pw) < MIN_PASSWORD_LEN:
        return f"UI_PASSWORD must be at least {MIN_PASSWORD_LEN} characters"
    return None


def announce_login() -> None:
    """Remind, at startup, where the dashboard password lives. The password
    itself is never logged: logs get shipped, pasted and kept."""
    print(
        "[INFO] Dashboard login: any username, password = UI_PASSWORD from the "
        ".env file this container was started with (not printed here).",
        flush=True,
    )


def _recent_failures(ip: str) -> deque:
    q = _failures[ip]
    cutoff = _clock() - FAILURE_WINDOW
    while q and q[0] < cutoff:
        q.popleft()
    if not q:
        _failures.pop(ip, None)
    return q


def require_auth(request: Request, credentials: HTTPBasicCredentials = Depends(_basic)):
    if request.url.path in PUBLIC_PATHS:
        return True
    pw = os.getenv("UI_PASSWORD")
    if not pw:
        raise HTTPException(status_code=503, detail="UI_PASSWORD not configured")
    ip = request.client.host if request.client else "?"
    recent = _recent_failures(ip)
    if len(recent) >= MAX_FAILURES:
        wait = int(FAILURE_WINDOW - (_clock() - recent[0])) + 1
        raise HTTPException(
            status_code=429,
            detail="Too many failed logins",
            headers={"Retry-After": str(wait)},
        )
    # compare bytes: compare_digest on str raises for non-ASCII input
    if credentials is None or not secrets.compare_digest(
        credentials.password.encode(), pw.encode()
    ):
        if credentials is not None:  # a bare first request is not a guess
            _failures[ip].append(_clock())
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Basic"},
        )
    return True


def reject_cross_site(request: Request) -> None:
    """403 a request a cross-site <form> could have made.

    A plain form post is a "simple" request (no preflight), and the browser
    replays cached Basic credentials with it. Accepted: a JSON content type
    (forces a preflight), htmx's HX-Request (a form cannot set it), or a
    request whose Sec-Fetch-Site is absent (curl, scripts) or same-origin.
    """
    if request.headers.get("content-type", "").startswith("application/json"):
        return
    if request.headers.get("HX-Request") == "true":
        return
    if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
        raise HTTPException(status_code=403, detail="cross-site post refused")
