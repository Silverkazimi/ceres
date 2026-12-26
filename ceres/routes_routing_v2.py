"""Account-scoped v2 routing endpoints; release kinds come from configuration.

Create, state, attach and stop are local. LP claim reads metered fresh pool and
maintainer DEC context. Reconcile calls one metered chain or game lookup per request.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from fastapi import APIRouter, HTTPException, Request, Response

from . import client_limits, harvest_evidence, harvest_routing as routing, routing_runs_v2 as runs
from . import __version__
from .routes_board import _config, _require_same_origin
from .security import player_for_request


router = APIRouter()
_log = logging.getLogger("ceres.routing")
_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_STAGES = {"start", "layout", "wallet", "claim", "head", "prepare", "sign", "attach", "release", "reconcile", "unknown"}


def _clean(value, limit=300) -> str:
    """One bounded printable line; control characters never reach the log."""
    return re.sub(r"[^\x20-\x7e]", " ", str(value))[:limit]


def _refused(request: Request, player: str, exc: Exception) -> HTTPException:
    """: a 409 used to log only its status; keep the reason (a plain RoutingError text, never a payload).
    : a paced confirmation read is a 429 with Retry-After -- "read later", never a refusal."""
    if isinstance(exc, runs.RoutingRateLimited):
        return HTTPException(429, str(exc), headers={"Retry-After": str(max(1, round(exc.retry_after)))})
    _log.warning("refused path=%s player=%s reason=%s", request.url.path.rsplit("/", 1)[-1], _clean(player, 40), _clean(exc))
    return HTTPException(409, str(exc))


@router.get("/api/harvest/routing/v2/kinds")
async def enabled_kinds(request: Request, player: str | None = None):
    """Expose server release switches without a chain or game context read."""
    player_for_request(request, player)
    return {"enabled_kinds": sorted(_config(request).routing_kinds),
            "offer_only_kinds": sorted(_config(request).routing_offer_kinds),
            "signing_enabled": bool(_config(request).harvest_routing_signing_enabled)}


async def _body(request: Request) -> dict:
    """Read one same-origin JSON body; makes zero outbound calls."""
    _require_same_origin(request)
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(422, "Invalid v2 routing request") from exc
    if not isinstance(body, dict):
        raise HTTPException(422, "Invalid v2 routing request")
    return body


def _execute(request: Request, player: str, run_id: str, action):
    """Lock one account, read one run, and invoke one local or bounded action.

    IN-1264 round 3 (L2): a held id-less claim's own-history read never runs under the account lock. Phase 1 (locked,
    token checked) leases the due claims; phase 2 reads Hive with the lock released; phase 3 (locked again) applies
    the proofs to the re-read record before the action. Nothing is due for a claim before its bound (about 12
    minutes with a verified envelope, else 65), and each claim is read at most once a minute, so a live run's state and reconcile calls are not stalled."""
    root = _config(request).root
    with runs.locked(root, player) as folder:
        record = runs.read(folder, player, run_id)
        runs.verify_token(record, request.headers.get("x-run-token"))   # the run's own token; a name or a run id alone opens nothing
        from .routes_confirm import ledger_routing_release
        # An existing ledger proof (no Hive read) frees a claim first, so no new read is leased for it.
        runs.replay_release(folder, record, lambda operations: ledger_routing_release(request, player, operations))
        due = runs.held_due(folder, record)
    proven = runs.prove_held(due, _held_lookup(request, player)) if due else []
    with runs.locked(root, player) as folder:
        record = runs.read(folder, player, run_id)
        runs.verify_token(record, request.headers.get("x-run-token"))
        runs.replay_release(folder, record, lambda operations: ledger_routing_release(request, player, operations))
        runs.apply_held(folder, record, proven, _held_fence(request, player))   # IN-1264 rounds 2 and 3
        runs.check_attached(folder, record)                                     # IN-1264 round 3, M4
        return runs.public(action(folder, record))


def _held_lookup(request: Request, player: str):
    """IN-1264 rounds 2 and 3: the server's own proof for a held id-less claim, begun or not."""
    from .routes_confirm import ledger_held_release

    def lookup(operations, **bounds):
        try:
            return ledger_held_release(request, player, operations, **bounds)
        except Exception as exc:   # a failed own-history read proves nothing: the claim stays held, read again later
            _log.warning("held_read_failed player=%s error=%s", _clean(player, 40), type(exc).__name__)
            return {"status": "unproven", "scan": bounds.get("scan") or {}, "next_in_s": runs.UNBEGUN_MIN_RETRY_S}
    return lookup


_unbegun_lookup = _held_lookup   # round-2 name


def _held_fence(request: Request, player: str):
    """IN-1264 round 3 (L1): free a claim only while the confirm ledger still shows the attempts its proof saw."""
    from .routes_confirm import ledger_release_fence
    return lambda operations, fingerprint, envelope: ledger_release_fence(request, player, operations, fingerprint, envelope)


@router.post("/api/harvest/routing/v2/run")
async def create_run(request: Request, player: str | None = None):
    """Load one server preview and persist its manifest; makes zero outbound calls."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        preview = harvest_evidence.load_preview(player, body.get("preview_id"), body.get("preview_digest"))
        if preview is None or not preview.get("setup_etag"):   # only a preview of the stored setup can start a run
            raise routing.RoutingError("Routing preview expired or changed")
        # IN-1264 rounds 2 and 3: starting routing frees this account's held id-less claims (begun or not), on the
        # server's own proof only (past Hive's expiry, own history read), and checks claims it attached; it never
        # blocks the new run.
        try:
            await asyncio.to_thread(runs.release_account_unbegun, _config(request).root, player,
                                    _held_lookup(request, player), _held_fence(request, player))
        except Exception as exc:   # a failed own-history read leaves the claim held; the new run goes ahead
            _log.warning("unbegun_release_failed player=%s error=%s", _clean(player, 40), type(exc).__name__)
        return await asyncio.to_thread(_create, request, player, preview)
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


def _create(request: Request, player: str, preview: dict) -> dict:
    """Serialize creation for one account; makes zero outbound calls."""
    with runs.locked(_config(request).root, player) as folder:
        record = runs.create(folder, player, preview, set(_config(request).routing_kinds), request.headers.get("x-run-token"))
        return runs.public(record)   # keeps `run_token`: shown once, to the page that created the run


@router.post("/api/harvest/routing/v2/state")
async def state(request: Request, player: str | None = None):
    """Read one run; a declared reload stops unsent work, with zero calls."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
                                       lambda folder, record: runs.stop(folder, record)
                                       if body.get("reload") is True else record)
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/claim")
async def claim_bundle(request: Request, player: str | None = None):
    """Claim one immutable bundle; meter LP reads and return unsigned ops."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.claim(folder, record, body.get("bundle_id"),
                set(_config(request).routing_kinds), bool(_config(request).harvest_routing_signing_enabled),
                body.get("excluded_route_ids")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/exclude")
async def exclude_share(request: Request, player: str | None = None):
    """: tick or untick one sale share of a planned bundle; stored in the run, read by the claim."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.set_excluded(folder, record, body.get("bundle_id"), body.get("route_id"), body.get("excluded")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/handoff")
async def hand_off_bundle(request: Request, player: str | None = None):
    """: the one-time wallet hand-off mark of a claimed bundle; a second one is refused."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.hand_off(folder, record, body.get("bundle_id")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/attach")
async def attach_transaction(request: Request, player: str | None = None):
    """Bind one wallet transaction id to all claimed members; zero outbound calls."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.attach(folder, record, body.get("bundle_id"), body.get("tx_id")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/unsent")
async def mark_unsent(request: Request, player: str | None = None):
    """Release an id-less claim only on the server's durable sign-only envelope and own-history proof."""
    body = await _body(request)
    player = player_for_request(request, player)
    from .routes_confirm import ledger_routing_release

    def act(folder, record):
        # fix round 1 (MEDIUM-3): the server's own proof, never the browser's claim.
        status = record.get("bundles", {}).get(body.get("bundle_id")) or {}
        operations = (status.get("claim") or {}).get("operations")
        proof = ledger_routing_release(request, player, operations) if operations else None
        return runs.mark_unsent(folder, record, body.get("bundle_id"), absence_proof=proof)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"), act)
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/release")
async def release_unsigned(request: Request, player: str | None = None):
    """A browser cannot release a signed claim from its own wallet or queue report."""
    raise HTTPException(409, "Routing claims require server-confirmed release")


@router.post("/api/harvest/routing/v2/head")
async def counted_hive_head(request: Request, player: str | None = None):
    """Return one server-metered head for the existing signed queue's preparation."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.head(folder, record, body.get("bundle_id")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/envelope")
async def bind_sign_only_envelope(request: Request, player: str | None = None):
    """Persist a server-checked expiry before the sign-only wallet prompt opens."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.bind_envelope(folder, record, body.get("bundle_id"), body.get("transaction")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/reconcile")
async def reconcile_transaction(request: Request, player: str | None = None):
    """At most one counted probe or verdict lookup per request (the shared confirmer schedules them; )."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"),
            lambda folder, record: runs.reconcile(folder, record, body.get("bundle_id"),
                body.get("mode"), body.get("operation_index")))
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/stop")
async def stop_run(request: Request, player: str | None = None):
    """Stop unclaimed work while preserving claimed reservations; zero calls."""
    body = await _body(request)
    player = player_for_request(request, player)
    try:
        return await asyncio.to_thread(_execute, request, player, body.get("run_id"), runs.stop)
    except routing.RoutingError as exc:
        raise _refused(request, player, exc) from exc


@router.post("/api/harvest/routing/v2/discard")
async def discard_run(request: Request, player: str | None = None):
    """: the page is leaving (refresh, close) or starting over: delete this run now. Whatever may already have been sent is kept as a tiny safety record.
    Idempotent: a run that is already gone answers ok."""
    body = await _body(request)
    player = player_for_request(request, player)
    client_limits.limit(request, "routing")

    def work():
        with runs.locked(_config(request).root, player) as folder:
            try:
                record = runs.read(folder, player, body.get("run_id"))
                runs.verify_token(record, request.headers.get("x-run-token") or body.get("run_token"))   # a beacon cannot set headers
            except routing.RoutingError:
                return {"ok": True}   # missing, or not yours: the same answer
            runs.retire(folder, record)
            return {"ok": True}
    return await asyncio.to_thread(work)


@router.get("/api/harvest/routing/v2/safety")
async def safety_list(request: Request, player: str | None = None):
    """Compatibility response for stale pages; silent reservations are never exposed to the UI."""
    player = player_for_request(request, player)
    client_limits.limit(request, "routing")
    return {"records": []}


@router.post("/api/harvest/routing/v2/safety/check")
async def safety_check(request: Request, player: str | None = None):
    """Compatibility endpoint for stale pages; no manual safety controls remain."""
    body = await _body(request)
    player = player_for_request(request, player)
    client_limits.limit(request, "routing")
    record_id = body.get("record_id")
    if not isinstance(record_id, str) or len(record_id) > 100:
        raise HTTPException(422, "Invalid record")
    return {"state": "gone", "records": []}


@router.post("/api/harvest/routing/v2/client-report")
async def client_report(request: Request, player: str | None = None):
    """: the browser reports why a routing step failed (the wallet part never reaches the server otherwise).

    Allowlisted fields only; operation bodies, signed bytes and keys are never accepted. Best effort: always 204.
    """
    body = await _body(request)
    player = player_for_request(request, player)
    def token(key):
        value = body.get(key)
        return value if isinstance(value, str) and _TOKEN.fullmatch(value) else None
    def flag(key):
        return body.get(key) if isinstance(body.get(key), bool) else None
    def count(key):
        value = body.get(key)
        return value if type(value) is int and 0 <= value <= 10_000_000 else None
    stage = token("stage")
    record = {
        "version": __version__, "player": _clean(player, 40), "stage": stage if stage in _STAGES else "unknown",
        "run_id": token("run_id"), "bundle_id": token("bundle_id"), "wallet": token("wallet"),
        "operations": count("operations"), "bytes": count("bytes"), "error_name": token("error_name"),
        "error": _clean(body.get("error", "")), "declined": flag("declined"), "broadcasted": flag("broadcasted"),
        "retryable": flag("retryable"), "has_tx_id": flag("has_tx_id"), "wallet_asked": flag("wallet_asked"),
    }
    # Keep the report shape useful while ensuring the account field is tagged
    # before it enters any handler (including non-redacting dev handlers).
    from .logging_setup import redact, redacting
    payload = json.dumps(record, separators=(",", ":"))
    _log.warning("client_report %s", redact(payload) if redacting() else payload)
    return Response(status_code=204)
