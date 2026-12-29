"""The one Ceres login (; single login, maintainer 28 Dec 2026). Any board can be viewed without it; saving and signing need it. The login signs a text,
never a transaction.

A HiveAuth login is held in an HttpOnly cookie, so no page script can read it. A Keychain login is never stored: the open page holds its token in memory
and sends it as `Authorization: Bearer`, so it ends with the page; only the next Ceres page of the same tab may take it over (`/api/auth/handover`). A cookie is sent by itself, so a request that changes something and
is authorised by the cookie must also carry `X-Ceres-Request: 1` and this server's own Origin (`session_token`). `Authorization: Bearer` stays for callers
that are not a browser page: the laptop's Ceres forwarding to its account home (account_home.py) and command-line use."""
from __future__ import annotations

import asyncio
import functools
import logging
import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import auth, client_limits, hive_authority
from .routes_board import _require_same_origin
from .security import InvalidPlayer, validate_player

router = APIRouter()
DELETE_SCOPES = {
    "space": "all saved data: routing setup, staged changes and their older versions on this server",
    "cache": "cached game data of this account on this server",
}
logger = logging.getLogger("ceres.auth")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
NO_STORE = {"Cache-Control": "no-store"}


def _session_file(state):
    root = getattr(getattr(state, "ceres_config", None), "root", None)
    return Path(root) / "auth" / "sessions.sqlite3" if root else None


class LoginStore(auth.Sessions):
    """The login file behind the routes: an error while it is read or written is a plain 503. Nobody gets in, and nothing is deleted."""


def _or_unavailable(name: str):
    method = getattr(auth.Sessions, name)

    @functools.wraps(method)
    def guarded(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except sqlite3.Error as exc:
            logger.error("the login file cannot be used: %s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="logins are not available right now") from exc
    return guarded


for _name in ("create", "get", "revoke", "revoke_account", "forget", "offer", "leave", "take", "end_left"):
    setattr(LoginStore, _name, _or_unavailable(_name))


def _state(request: Request):
    state = request.app.state
    if not hasattr(state, "auth_challenges"):
        try:
            state.auth_sessions = LoginStore(_session_file(state))
        except (OSError, sqlite3.Error) as exc:   # unreadable or broken: say so, never delete or replace the file by itself
            logger.error("the login file cannot be opened: %s", type(exc).__name__)
            raise HTTPException(status_code=503, detail="logins are not available right now") from exc
        state.auth_challenges = auth.Challenges()
    return state.auth_challenges, state.auth_sessions


def audience(request: Request) -> str:
    """The origin a signature is bound to. Hosted: the configured public origin (never a request header); local: the exact loopback origin."""
    configured = os.environ.get("CERES_PUBLIC_ORIGIN", "").strip().rstrip("/")
    if configured:
        return configured
    config = request.app.state.ceres_config
    if config.host in LOOPBACK or config.host == "":
        return f"http://{'127.0.0.1' if config.host in ('', '127.0.0.1') else config.host}:{config.port}"
    raise HTTPException(status_code=503, detail="login is not configured on this server")


async def _json(request: Request, limit: int = 8192) -> dict:
    _require_same_origin(request)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="request too large")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid request") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="invalid request")
    return body


def bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header[:7].lower() == "bearer " else None


def _secure(request: Request) -> bool:
    try:
        return audience(request).startswith("https://")
    except HTTPException:
        return False


def cookie_name(request: Request) -> str:
    """`__Host-` pins the cookie to this exact https host. A browser shares http cookies between all ports of 127.0.0.1, so the local name carries the port:
    two local copies of Ceres never overwrite each other's login."""
    return "__Host-ceres_login" if _secure(request) else f"ceres_login_{request.app.state.ceres_config.port}"


def old_cookie_name(request: Request) -> str:
    """The cookie of 1.17.0 and 1.17.1, which could hold a Keychain login for 30 days (incident, 29 Dec 2026). Never read again, only deleted: whichever of
    the laptop and the production server is updated first, no old login comes back."""
    return "__Host-ceres_session" if _secure(request) else f"ceres_session_{request.app.state.ceres_config.port}"


def set_session_cookie(request: Request, response: Response, token: str, lasts: int = auth.SESSION_MAX_SECONDS) -> None:
    response.set_cookie(cookie_name(request), token, max_age=lasts, path="/", secure=_secure(request), httponly=True, samesite="strict")


def clear_session_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(cookie_name(request), path="/", secure=_secure(request), httponly=True, samesite="strict")


def drop_old_cookie(request: Request, response: Response) -> None:
    if old_cookie_name(request) in request.cookies:
        response.delete_cookie(old_cookie_name(request), path="/", secure=_secure(request), httponly=True, samesite="strict")


def ends_cookie_login(request: Request) -> bool:
    """Was the login this request ended the one in the browser's cookie? A Keychain page that ends must not log out another tab's HiveAuth login."""
    token = bearer(request)
    return token is None or token == request.cookies.get(cookie_name(request))


def from_page(request: Request) -> bool:
    """The header only this page's own scripts can send: a cross-site form cannot set it, and a cross-site fetch needs a preflight Ceres never grants."""
    return request.headers.get("x-ceres-request") == "1"


def session_token(request: Request) -> str | None:
    """The caller's session token: the bearer header, else the login cookie. A cookie never authorises a change without `from_page` and a present, own Origin."""
    token = bearer(request)
    if token is not None:
        return token
    token = request.cookies.get(cookie_name(request))
    if token and request.method not in ("GET", "HEAD"):
        if not from_page(request) or not request.headers.get("origin"):
            raise HTTPException(status_code=403, detail="request refused; reload the page")
        _require_same_origin(request)
    return token or None


def live_session(request: Request) -> auth.Session | None:
    """The caller's session. One that came in the cookie counts only if its login may be kept in a cookie at all (`auth.remembered`)."""
    _challenges, sessions = _state(request)
    token = session_token(request)
    item = sessions.get(token)
    if item is not None and bearer(request) is None and not auth.remembered(item.wallet):
        sessions.revoke(token)
        return None
    return item


def session_account(request: Request) -> str:
    """The account of a valid session, else 401. Every private `/api/me/...` resource derives its account from this -- never from a name in the request."""
    item = live_session(request)
    account = item.account if item else None
    meant = request.headers.get("x-ceres-account")   # the account this page shows; another tab may have switched the login since
    if account is None or (meant is not None and meant != account):
        raise HTTPException(status_code=401, detail="sign in required")
    return account


@router.post("/api/auth/challenge")
async def challenge(request: Request):
    client_limits.limit(request, "auth")
    body = await _json(request)
    try:
        account = validate_player(body.get("account"))
    except InvalidPlayer as exc:
        raise HTTPException(status_code=422, detail="invalid account") from exc
    purpose = body.get("purpose", "login")
    if purpose not in auth.PURPOSES:
        raise HTTPException(status_code=422, detail="invalid purpose")
    challenges, _sessions = _state(request)
    scope = ""
    if purpose == "delete-all":
        scope = DELETE_SCOPES.get(body.get("scope"), "")   # the text the wallet shows is the server's own, never a client's wording
        if not scope:
            raise HTTPException(status_code=422, detail="invalid scope")
    try:
        item = challenges.issue(account=account, purpose=purpose, audience=audience(request), binding=str(body.get("binding") or ""), scope=scope)
    except auth.AuthError as exc:
        raise HTTPException(status_code=429 if "too many" in str(exc) else 422, detail=str(exc)) from exc
    return {"challenge_id": item.challenge_id, "message": item.message, "expires_in": auth.CHALLENGE_TTL_SECONDS}


async def prove(request: Request, body: dict, purpose: str):
    """One fresh, purpose-bound proof that the signer controls the account (shared by the login and the deletion). Returns the consumed challenge."""
    challenges, _sessions = _state(request)
    try:
        item = challenges.take(body.get("challenge_id"), body.get("verifier"))
    except auth.AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if item.purpose != purpose:
        raise HTTPException(status_code=401, detail="this signature was made for something else")
    reader = getattr(request.app.state, "authority_reader", hive_authority.read_posting_authorities)
    try:
        authorities = await asyncio.to_thread(reader, item.account)
    except hive_authority.AuthorityReadError as exc:
        raise HTTPException(status_code=503, detail="the account could not be checked right now; try again") from exc
    signatures = body.get("signatures")
    if not auth.authority_satisfied(item.message.encode("utf-8"), signatures, authorities.get("posting"), authorities.get("delegates")):
        raise HTTPException(status_code=401, detail="the signature does not match this account's Posting authority")
    if not challenges.consume(item.challenge_id):  # a parallel request already used it: a challenge is good for exactly one use
        raise HTTPException(status_code=401, detail="this login was already used")
    return item


@router.post("/api/auth/verify")
async def verify(request: Request):
    client_limits.limit(request, "auth")
    body = await _json(request)
    _challenges, sessions = _state(request)
    item = await prove(request, body, "login")
    wallet = body.get("wallet") if body.get("wallet") in auth.WALLETS else ""
    try:
        lasts = auth.login_seconds(body.get("allowed_seconds"))   # the page can only shorten a login
        token = sessions.create(item.account, wallet=wallet, lasts=lasts)
    except auth.AuthError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    sessions.note("login", item.account, wallet)
    answer = {"account": item.account, "idle_seconds": lasts, "max_seconds": lasts}
    if not from_page(request):   # not a page: the caller keeps the token itself (the laptop's Ceres turns it into its own cookie)
        return JSONResponse({**answer, "token": token}, headers=NO_STORE)
    replaced = request.cookies.get(cookie_name(request))
    before = sessions.get(replaced)
    if before is not None:
        sessions.note("replaced", before.account, before.wallet)
    sessions.revoke(replaced)   # one login per browser: the new one replaces the old one
    if not auth.remembered(wallet):   # Keychain: the page keeps the token in memory and loses it with the page
        response = JSONResponse({**answer, "token": token}, headers=NO_STORE)
        clear_session_cookie(request, response)
        return response
    response = JSONResponse(answer, headers=NO_STORE)
    set_session_cookie(request, response, token, lasts)
    return response


@router.get("/api/auth/session")
async def session(request: Request):
    item = live_session(request)
    if item is None and from_page(request):   # the page asks on every load; "nobody" is a normal answer
        response = JSONResponse({"account": None}, headers=NO_STORE)
        drop_old_cookie(request, response)
        return response
    if item is None:
        raise HTTPException(status_code=401, detail="sign in required")
    return JSONResponse({"account": item.account, "wallet": item.wallet, "expires_at": int(item.expires),
                         "latest_end": int(item.issued + auth.SESSION_MAX_SECONDS)}, headers=NO_STORE)


@router.post("/api/auth/handover")
async def handover(request: Request):
    """The page is about to open another Ceres page: a one-time code for its Keychain login (`auth.Sessions.offer`)."""
    client_limits.limit(request, "auth_move")
    _require_same_origin(request)
    session_account(request)
    _challenges, sessions = _state(request)
    code = sessions.offer(bearer(request))
    if code is None:
        raise HTTPException(status_code=409, detail="this login does not move")
    return JSONResponse({"code": code, "expires_in": auth.HANDOVER_SECONDS}, headers=NO_STORE)


@router.post("/api/auth/handover/leave")
async def handover_leave(request: Request):
    """That page is gone. Its login moved on or waits for the next page until the code runs out; without a code it ends now. The page's last saves, sent
    together with this, are still accepted until then (`auth.Sessions`)."""
    _require_same_origin(request)
    _challenges, sessions = _state(request)
    token = bearer(request)
    left = sessions.leave(token)
    if left == "waits":   # once per move, however often it is reported
        asyncio.get_running_loop().call_later(auth.HANDOVER_SECONDS + 1, _end_left, sessions)
    elif not left:
        account = sessions.account_for(token)
        sessions.revoke(token)
        if account is not None:
            sessions.note("logout", account)
    return JSONResponse({"ok": True}, headers=NO_STORE)


def _end_left(sessions) -> None:
    try:
        sessions.end_left()
    except HTTPException:   # the login file cannot be used now (already logged); the token opens nothing, and the next handover tries again
        pass


@router.post("/api/auth/handover/take")
async def handover_take(request: Request):
    """The next page trades the code for a token of its own. The login itself stays as it was; nothing is written to the login history."""
    client_limits.limit(request, "auth_move")
    body = await _json(request)
    if not from_page(request):
        raise HTTPException(status_code=403, detail="request refused; reload the page")
    _challenges, sessions = _state(request)
    _end_left(sessions)
    taken = sessions.take(body.get("code"), body.get("account"))
    if taken is None:
        raise HTTPException(status_code=401, detail="sign in required")
    token, item = taken
    return JSONResponse({"account": item.account, "wallet": item.wallet, "expires_at": int(item.expires),
                         "latest_end": int(item.issued + auth.SESSION_MAX_SECONDS), "token": token}, headers=NO_STORE)


@router.post("/api/auth/logout")
async def logout(request: Request):
    _require_same_origin(request)
    _challenges, sessions = _state(request)
    token = session_token(request)
    meant, account = request.headers.get("x-ceres-account"), sessions.account_for(token)
    if account is not None and meant is not None and meant != account:   # an old tab: the login is somebody else's by now
        raise HTTPException(status_code=401, detail="sign in required")
    sessions.revoke(token)
    if account is not None:   # `replaced`: the laptop's Ceres ends the login a new one took the place of (account_home.py)
        sessions.note("replaced" if request.headers.get("x-ceres-replaced") == "1" else "logout", account)
    response = JSONResponse({"ok": True}, headers=NO_STORE)
    if ends_cookie_login(request):
        clear_session_cookie(request, response)
    return response


@router.post("/api/auth/logout-all")
async def logout_all(request: Request):
    """End every login of this account, on every device."""
    account = session_account(request)
    _challenges, sessions = _state(request)
    ended = sessions.revoke_account(account)
    sessions.note("logout-all", account)
    response = JSONResponse({"ok": True, "ended": ended}, headers=NO_STORE)
    if ends_cookie_login(request) or sessions.get(request.cookies.get(cookie_name(request))) is None:
        clear_session_cookie(request, response)
    return response
