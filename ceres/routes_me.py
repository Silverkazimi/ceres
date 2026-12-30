""": the signed-in player's own space (`/api/me/...`). The account always comes from the login session, never from a name in the request."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from . import changes_store, client_limits, player_space, retention, routes_auth, routing_store, signing_rights
from .routes_auth import _state, prove, session_account
from .routes_board import _config, _require_same_origin

router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}


def _document_response(document: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(document, status_code=status, headers={**NO_STORE, "ETag": player_space.etag(document)})


def _refusal(error: player_space.SpaceError) -> JSONResponse:
    body: dict = {"detail": str(error)}
    if error.current is not None:
        body["current"] = error.current
    return JSONResponse(body, status_code=error.status, headers=NO_STORE)


@router.post("/api/me/delete")
async def delete_my_data(request: Request):
    """ (W3b): delete the account's saved space or cached data. Needs a FRESH Posting signature made for exactly this deletion (a login session is not enough:
    whoever holds an open page must not be able to erase a player's setup). Works with or without a session; sessions of the account end with it."""
    client_limits.limit(request, "auth")
    body = await routes_auth._json(request)
    scope = body.get("scope")
    if scope not in routes_auth.DELETE_SCOPES:
        raise HTTPException(status_code=422, detail="invalid scope")
    item = await prove(request, body, "delete-all")
    if item.scope != routes_auth.DELETE_SCOPES[scope]:
        raise HTTPException(status_code=401, detail="this signature was made for something else")
    root = _config(request).root
    if scope == "space":
        _state(request)[1].forget(item.account)   # logins and login history, first: an error here means nothing was deleted, and no device can upload its copy again
        result = await asyncio.to_thread(retention.delete_space, root, item.account)
    else:
        result = await asyncio.to_thread(retention.delete_cache, root, item.account)
    return JSONResponse({"account": item.account, "scope": scope, **result}, headers=NO_STORE)


@router.get("/api/me/export")
async def export_everything(request: Request, account: str = Depends(session_account)):
    client_limits.limit(request, "space_read")
    return JSONResponse(await asyncio.to_thread(player_space.export_all, _config(request).root, account), headers=NO_STORE)


# Staged changes and the right to sign them (library/plans/online-profile-2026-12-28.md). Declared before the `{kind}` routes.
def _changes_answer(request: Request, body: dict, tag: str) -> Response:
    headers = {**NO_STORE, "ETag": tag}
    if request.method == "GET" and request.headers.get("if-none-match", "").strip() == tag:   # the 10 s question costs one tiny answer
        return Response(status_code=304, headers=headers)
    return JSONResponse(body, headers=headers)


def _change_refused(refusal: changes_store.ChangeRefusal) -> JSONResponse:
    body: dict = {"detail": str(refusal), "code": refusal.code}
    for name in ("op_index", "change_id", "current"):
        if getattr(refusal, name) is not None:
            body[name] = getattr(refusal, name)
    return JSONResponse(body, status_code=refusal.status, headers={**NO_STORE, **({"ETag": refusal.tag} if refusal.tag else {})})


async def _small_json(request: Request, limit: int) -> dict:
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail="too much at once")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="invalid request") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="invalid request")
    return body


@router.get("/api/me/changes")
async def read_changes(request: Request, account: str = Depends(session_account)):
    client_limits.limit(request, "space_read")
    try:
        return _changes_answer(request, *await asyncio.to_thread(changes_store.read, _config(request).root, account))
    except player_space.SpaceError as exc:
        return _refusal(exc)


@router.patch("/api/me/changes")
async def change_changes(request: Request, account: str = Depends(session_account)):
    _require_same_origin(request)
    client_limits.limit(request, "space_write")
    body = await _small_json(request, 3 * 1024 * 1024)
    try:
        return _changes_answer(request, *await asyncio.to_thread(changes_store.apply_ops, _config(request).root, account, body.get("ops"),
                                                                  leaving=body.get("leaving") is True))
    except changes_store.ChangeRefusal as refusal:
        return _change_refused(refusal)
    except player_space.SpaceError as exc:
        return _refusal(exc)


@router.post("/api/me/changes/import")
async def import_changes(request: Request, account: str = Depends(session_account)):
    _require_same_origin(request)
    client_limits.limit(request, "space_write")
    body = await _small_json(request, 3 * 1024 * 1024)
    try:
        report, view, tag = await asyncio.to_thread(lambda: changes_store.import_record(
            _config(request).root, account, body.get("name"), body.get("raw"), synced=body.get("synced") is True))
    except changes_store.ChangeRefusal as refusal:
        return _change_refused(refusal)
    except player_space.SpaceError as exc:
        return _refusal(exc)
    return _changes_answer(request, {**view, "report": report}, tag)


@router.post("/api/me/signing")
async def signing(request: Request, account: str = Depends(session_account)):
    """Ask for, keep, use and end the right to sign staged changes; `look` checks unclear ones on Hive."""
    _require_same_origin(request)
    client_limits.limit(request, "signing")
    body = await _small_json(request, 256 * 1024)
    root = _config(request).root
    try:
        if body.get("action") == "look":
            view, tag = await asyncio.to_thread(signing_rights.look, root, account)
            return _changes_answer(request, view, tag)
        answer, view, tag = await asyncio.to_thread(signing_rights.act, root, account, body)
    except changes_store.ChangeRefusal as refusal:
        return _change_refused(refusal)
    except player_space.SpaceError as exc:
        return _refusal(exc)
    return _changes_answer(request, {**view, "answer": answer}, tag)


@router.get("/api/me/{kind}")
async def read_document(kind: str, request: Request, account: str = Depends(session_account)):
    client_limits.limit(request, "space_read")
    reader = routing_store.read if kind == "routing" else (lambda root, name: player_space.read(root, name, kind))
    try:
        document = await asyncio.to_thread(reader, _config(request).root, account)
    except player_space.SpaceError as exc:
        return _refusal(exc)
    if document is None:
        return JSONResponse({"exists": False}, headers=NO_STORE)
    if request.headers.get("if-none-match", "").strip() == player_space.etag(document):   # the 10 s poll costs one tiny answer
        return Response(status_code=304, headers={**NO_STORE, "ETag": player_space.etag(document)})
    return _document_response(document)


@router.patch("/api/me/routing")
async def change_routing(request: Request, account: str = Depends(session_account)):
    """: the one way the routing screen changes the stored setup: a batch of small operations applied on the server under the account lock
    (routing_store). 409 `duplicate` names the route that already exists; a refusal carries the current document so the page shows what is stored."""
    _require_same_origin(request)
    client_limits.limit(request, "space_write")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > 256 * 1024:
        raise HTTPException(status_code=413, detail="too many changes at once")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid request") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="invalid request")
    try:
        document, merged = await asyncio.to_thread(routing_store.apply_ops, _config(request).root, account, body.get("ops"),
                                                   if_match=request.headers.get("if-match"))
    except routing_store.StoreRefusal as refusal:
        detail: dict = {"detail": str(refusal), "code": refusal.code}
        if refusal.op_index is not None:
            detail["op_index"] = refusal.op_index
        if refusal.existing_id:
            detail["existing_id"] = refusal.existing_id
        if refusal.current is not None:
            detail["current"] = refusal.current
        return JSONResponse(detail, status_code=refusal.status, headers=NO_STORE)
    except player_space.SpaceError as exc:
        return _refusal(exc)
    response = _document_response(document)
    if merged:
        response.headers["X-Routing-Merged"] = str(len(merged))
    return response


@router.put("/api/me/{kind}")
async def write_document(kind: str, request: Request, account: str = Depends(session_account)):
    """No page saves a whole document any more. An old page still tries: its copy could undo another device's edits (, routing) or bring back what
    was signed since (staged changes, 28 Dec 2026)."""
    _require_same_origin(request)
    client_limits.limit(request, "space_write")
    if kind not in player_space.KINDS:
        return JSONResponse({"detail": "unknown document"}, status_code=404, headers=NO_STORE)
    text = ("routing changes are saved one change at a time (PATCH /api/me/routing); reload the page" if kind == "routing"
            else "Ceres was updated. Reload this page: staged changes are saved one at a time now.")
    return JSONResponse({"detail": text, "code": "use_patch"}, status_code=409, headers=NO_STORE)
