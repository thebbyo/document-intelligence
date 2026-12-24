"""Who may call the API, how often, and the headers every response carries."""

import hashlib
import hmac
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .config import settings

COOKIE = "docintel_session"
SMALL_REQUEST_MB = 8  # the largest correction or paste the API accepts is about half of this
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; font-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}


def _match(key: str) -> str | None:
    """Compares against every key in constant time."""
    found = None
    for known, name in settings().keyring.items():
        if hmac.compare_digest(known.encode(), key.encode()):
            found = name
    return found


def _sign(name: str, expires: int) -> str:
    # Sessions are signed with the user's own key, so removing a key from the server ends its sessions.
    key = next(k for k, n in settings().keyring.items() if n == name)
    return hmac.new(key.encode(), f"{name}|{expires}".encode(), hashlib.sha256).hexdigest()


def open_session(key: str, response: Response) -> str:
    name = _match(key)
    if name is None:
        raise HTTPException(401, "That access key is not valid.")
    expires = int(time.time()) + settings().session_hours * 3600
    response.set_cookie(
        COOKIE,
        f"{name}|{expires}|{_sign(name, expires)}",
        max_age=settings().session_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=settings().cookie_secure,
        path="/api",
    )
    return name


def _from_cookie(value: str) -> str | None:
    try:
        name, expires, signature = value.rsplit("|", 2)
        if int(expires) < time.time() or name not in settings().keyring.values():
            return None
        return name if hmac.compare_digest(signature, _sign(name, int(expires))) else None
    except ValueError:
        return None


def actor(request: Request) -> str:
    """The caller's name, for the audit trail. Raises 401 when keys are configured and none is presented."""
    if not settings().keyring:
        return "local"
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    name = _match(token) if scheme.lower() == "bearer" and token else None
    name = name or _from_cookie(request.cookies.get(COOKIE, ""))
    if name is None:
        raise HTTPException(401, "Sign in with an access key.", headers={"WWW-Authenticate": "Bearer"})
    return name


def _refusal(request: Request) -> Response | None:
    """Decides from the headers alone. The framework reads a whole upload before any route can check who sent it."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if request.url.path != "/api/session":
        try:
            actor(request)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, e.status_code, e.headers)
    if "transfer-encoding" in request.headers:
        return JSONResponse({"detail": "Send the request with a Content-Length."}, 411)
    limit = settings().max_request_mb if request.url.path == "/api/documents" else SMALL_REQUEST_MB
    if int(request.headers.get("content-length") or 0) > limit * 1024 * 1024:  # the server has checked it is a number
        return JSONResponse({"detail": f"The request is larger than {limit} MB. Send fewer files at a time."}, 413)
    return None


class Guard(BaseHTTPMiddleware):
    """Turns requests away early, limits their rate and adds response headers.

    The rate is a sliding window per client. Behind several replicas, limit at the proxy instead.
    """

    def __init__(self, app):
        super().__init__(app)
        self.seen: dict[str, deque[float]] = defaultdict(deque)

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/api/") and request.url.path != "/api/health" and not self._allow(request):
            response = JSONResponse(
                {"detail": "Too many requests. Wait a minute and try again."}, 429, {"Retry-After": "60"}
            )
        elif refused := _refusal(request):
            response = refused
        else:
            response = await call_next(request)
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _allow(self, request: Request) -> bool:
        now = time.monotonic()
        client = request.client.host if request.client else "?"
        # Guessing keys is limited far more tightly than normal use.
        login = request.url.path == "/api/session" and request.method == "POST"
        bucket, limit = (f"login:{client}", 10) if login else (client, settings().rate_limit_per_minute)
        window = self.seen[bucket]
        while window and window[0] < now - 60:
            window.popleft()
        if len(window) >= limit:
            return False
        window.append(now)
        if len(self.seen) > 10_000:
            self.seen = defaultdict(deque, {k: v for k, v in self.seen.items() if v and v[-1] > now - 60})
        return True
