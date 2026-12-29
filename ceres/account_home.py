""" (maintainer ruling 20 Dec 2026, plan section 2.6 option A): a Ceres that is not the account's home forwards the account to it.

With `CERES_ACCOUNT_HOME=https://<atlas host>` set (the maintainer's laptop), the login (`/api/auth/*`) and every account document (`/api/me/*`) are answered
by that home server, never by this process's own player space. So the laptop's Ceres reads and saves the one stored routing on the production server, through the
maintainer's own the production server login, and keeps no routing of its own. Unset (the production server itself, tests, CI), nothing changes.

What is forwarded: the method, the path and query, the body (already capped by the 4 MiB body limit), and only Authorization, Content-Type, If-Match,
If-None-Match, X-Ceres-Request and X-Ceres-Account. No cookie, no Origin (the browser's same-origin check is done here first, against this server), no client address.
A HiveAuth login lives in THIS server's HttpOnly cookie: the home answers the login with a token, this server puts it in the cookie and never shows it to
the page, and sends it to the home as the Authorization header of each later request. A Keychain login is never kept here: the page gets its token, holds
it in memory and sends it itself.
What comes back: the status, the body, and only Content-Type, ETag, X-Routing-Merged and Cache-Control. A home that cannot be reached answers 502 within
FORWARD_TIMEOUT_S; nothing is ever answered from a local copy instead.
"""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

ENV = "CERES_ACCOUNT_HOME"
PREFIXES = ("/api/auth/", "/api/me/")
FORWARD_TIMEOUT_S = 10
REQUEST_HEADERS = ("authorization", "content-type", "if-match", "if-none-match", "x-ceres-request", "x-ceres-account")
RESPONSE_HEADERS = ("content-type", "etag", "x-routing-merged", "cache-control")
MAX_ANSWER_BYTES = 4 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):   # a redirect is an answer to report, never a second destination to follow
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def home(value: str | None = None) -> str | None:
    """The configured home origin (scheme://host[:port]), or None. Only an https origin without path, query or credentials is accepted."""
    raw = (os.getenv(ENV, "") if value is None else value).strip()
    if not raw:
        return None
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError(f"{ENV} must be an https origin such as https://ceres.example.com")
    return f"https://{parsed.netloc}"


def forwards(path: str) -> bool:
    return any(path.startswith(prefix) for prefix in PREFIXES)


def safe_path(path: str) -> bool:
    """A forwarded path stays inside /api/auth/ or /api/me/: no dot segment, and no decoded ?, #, % or backslash (which would change where it lands)."""
    return not any(mark in path for mark in ("?", "#", "%", "\\")) and ".." not in path.split("/") and "/./" not in path and not path.endswith("/.")


def _call(origin: str, method: str, path_and_query: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(origin + path_and_query, data=body if body else None, method=method, headers=headers)
    try:
        with _OPENER.open(request, timeout=FORWARD_TIMEOUT_S) as answer:
            status, got, data = answer.status, answer.headers, answer.read(MAX_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as error:
        status, got, data = error.code, error.headers, error.read(MAX_ANSWER_BYTES + 1)
    if len(data) > MAX_ANSWER_BYTES:
        raise OSError("answer too large")
    kept = {name: got[name] for name in RESPONSE_HEADERS if got.get(name)}
    return status, kept, data


async def forward(request: Request, origin: str) -> Response:
    """Answer one /api/auth or /api/me request from the account home."""
    from . import routes_auth
    if request.method not in ("GET", "HEAD"):
        from .routes_board import _require_same_origin
        _require_same_origin(request)   # the browser's own check, against this server, before anything leaves
    body = await request.body()
    headers = {name: request.headers[name] for name in REQUEST_HEADERS if name in request.headers}
    path = request.scope.get("path", "")
    if path == "/api/auth/verify":
        headers.pop("x-ceres-request", None)   # the home must answer with the token, not with a cookie for its own host
    elif path not in ("/api/auth/challenge", "/api/auth/handover/take") and "authorization" not in headers:
        token = routes_auth.session_token(request)
        if token:
            headers["authorization"] = f"Bearer {token}"
    query = request.scope.get("query_string", b"").decode("latin-1")
    target = path + (f"?{query}" if query else "")
    try:
        status, kept, data = await asyncio.to_thread(_call, origin, request.method, target, body, headers)
    except (OSError, ValueError, http.client.HTTPException):
        return JSONResponse({"detail": "Your account home could not be reached. Nothing was saved or loaded."}, status_code=502,
                            headers={"Cache-Control": "no-store"})
    response = _keep_login(request, path, status, kept, data, body)
    replaced = request.cookies.get(routes_auth.cookie_name(request))
    if path == "/api/auth/verify" and response.status_code == 200 and routes_auth.from_page(request) and replaced:
        try:   # one login per browser: the home ends the one this new login replaced. Unanswered, it simply runs out there.
            await asyncio.to_thread(_call, origin, "POST", "/api/auth/logout", b"", {"authorization": f"Bearer {replaced}", "x-ceres-replaced": "1"})
        except (OSError, ValueError, http.client.HTTPException):
            pass
    return response


def _keep_login(request: Request, path: str, status: int, kept: dict[str, str], data: bytes, sent: bytes = b"") -> Response:
    from . import auth, routes_auth
    if path == "/api/auth/verify" and status == 200 and routes_auth.from_page(request):
        try:
            answer = json.loads(data)
            token = answer.pop("token")
        except (ValueError, KeyError, AttributeError, TypeError):
            token = None
        if not isinstance(token, str) or not 20 <= len(token) <= 100:
            return JSONResponse({"detail": "The login could not be completed. Try again."}, status_code=502, headers={"Cache-Control": "no-store"})
        try:
            wallet = json.loads(sent).get("wallet")
        except (ValueError, AttributeError):
            wallet = None
        if not auth.remembered(wallet):   # Keychain: never a cookie, here as on the home
            page_only: Response = JSONResponse({**answer, "token": token}, headers={"Cache-Control": "no-store"})
            routes_auth.clear_session_cookie(request, page_only)
            return page_only
        response: Response = JSONResponse(answer, headers={"Cache-Control": "no-store"})
        routes_auth.set_session_cookie(request, response, token, auth.login_seconds(answer.get("max_seconds")))
        return response
    response = Response(content=data, status_code=status, headers=kept)
    if path == "/api/auth/session":
        routes_auth.drop_old_cookie(request, response)
    if path in ("/api/auth/logout", "/api/auth/logout-all") and status == 200 and routes_auth.ends_cookie_login(request):
        routes_auth.clear_session_cookie(request, response)
    return response


async def middleware(request: Request, call_next):
    origin = getattr(request.app.state, "account_home", None)
    path = request.scope.get("path", "")   # the decoded path itself; request.url re-parses it, so a decoded ? would become a query
    if origin and forwards(path):
        raw = request.scope.get("raw_path", b"")
        if not safe_path(path) or b"%" in raw:   # account paths are plain words; any encoded character is refused, never forwarded
            return JSONResponse({"detail": "Invalid account path"}, status_code=400)
        try:
            return await forward(request, origin)
        except HTTPException as refused:
            return JSONResponse({"detail": refused.detail}, status_code=refused.status_code)
    return await call_next(request)


def read_json(origin: str, path: str, token: str | None) -> tuple[int, dict | None, str | None]:
    """A server-side GET on the account home with the page's own login (the routing preview reads the stored setup this way)."""
    headers = {"authorization": f"Bearer {token}"} if token else {}
    status, kept, data = _call(origin, "GET", path, None, headers)
    try:
        document = json.loads(data) if data else None
    except ValueError:
        document = None
    return status, document if isinstance(document, dict) else None, kept.get("etag")
