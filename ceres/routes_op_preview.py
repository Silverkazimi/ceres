"""Payload preview and post-broadcast verification routes for the inline editor."""

from __future__ import annotations

import json
import math
import logging
import time
import threading
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from .transaction_diagnostics import record_verification
from .hive_rpc import BY_ID_ADMIT, known_transaction_status
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from fides.op import Op
from fides import verify as fides_verify
from fides.game_verdict import game_verdict
from fides.verify import get_transaction, verify_chain
from fides_cards.ops import COMBINE_OP_ID
from fides_cards.verify import CardVerificationSpec
from fides_land.verify import LandVerificationSpec
from praetoria.api import SplinterlandsClient
from praetoria.land_analysis import LandClient
from mnemosyne.accounting import ROOT_CAUSES, operation_digest, phase_scope, run_scope

from . import client_limits
from . import capture as capture_mod
from . import combine_evidence
from . import capture_freshness
from .board import load_details_by_id, project_board, project_single_plot
from .card_browser import plot_label
from .op_preview import PreviewValidationError, build_preview, place_runis_by_live_plots, runi_place_in_collection
from .worksite_broadcast import build_worksite_cancel_preview, build_worksite_completion_preview, build_worksite_preview
from .building_broadcast import build_building_preview, build_work_order_preview, building_dec_funding, building_material_funding, material_funding
from .notices import format_notice, notice_catalog, verification_notice
from fides_land.ops import CUSTOM_JSON_ID, LandOpError
from .security import player_for_request
from .transaction_identity import app_identity
from .hive_rpc import ActivityReadError, _operation, _rpc

router = APIRouter()
_PLAN_COMBINE_VERIFY_LOCK = threading.Lock()  # one capture per known result.
logger = logging.getLogger("ceres.routes_op_preview")
NOT_APPLIED_SETTLE_BLOCKS = 20
NOT_APPLIED_MIN_ATTEMPTS = 2
NULL_ID_PROBE_SETTLE_SECONDS = 3900  # S10 round 2 / L2-04: no judgement before Hive's longest transaction expiration (1 h) plus a margin
# S3 / L2-02, tightened in S10: a node answering "not found" is not proof the transaction was never sent. A signed Hive transaction can still
# be included until ITS expiration, and the longest expiration Hive accepts is one hour; so a request with a transaction id is only called absent
# once it is older than that hour plus a margin (the same figure routing v2 uses). Until then the answer stays unknown.
TX_ABSENCE_GRACE_SECONDS = 3900
TX_LIFETIME_SECONDS = 3600
# transaction_status_api tracks about 64,000 blocks (~53 h) by default; a known-id proof is only asked well inside that.
KNOWN_ID_PROOF_DEPTH_S = 24 * 3600
MAX_VERIFY_OPERATIONS = 64  # a transaction carries a handful of operations; the verifier's duplicate check is quadratic
# a narrow, short-timeout client for the one live read the "complete" (Feed Worker)
# preview needs -- mirrors ceres/routes_harvest.py's `_client`, kept separate on purpose (that
# module's cache/pacing is tuned for the harvest boxes' own read volume, not this one-off check).
_worksite_client = LandClient(timeout=5.0, retries=1)


@phase_scope("chain_head")
def _inclusion_age_blocks(chain: dict[str, Any]) -> int | None:
    try:
        evidence = chain.get("evidence")
        if not isinstance(evidence, dict):
            return None
        inclusion_block = evidence.get("block_num")
        if isinstance(inclusion_block, bool) or not isinstance(inclusion_block, int):
            return None
        properties = fides_verify._http_rpc_call(
            fides_verify.HIVE_NODE_DEFAULT,
            "condenser_api.get_dynamic_global_properties",
            [],
        )
        if not isinstance(properties, dict):
            return None
        head_block = properties.get("head_block_number")
        if isinstance(head_block, bool) or not isinstance(head_block, int):
            return None
        age_blocks = head_block - inclusion_block
        if age_blocks < 0:
            return None
        evidence["head_block"] = head_block
        return age_blocks
    except Exception:
        return None


def _snapshot(request: Request, player: str):
    config = request.app.state.ceres_config
    try:
        report, _ref = capture_mod.latest_snapshot(config, player)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="no stored board is available; load the board before continuing") from exc
    if report is None:
        raise HTTPException(status_code=503, detail="no stored board is available; load the board before continuing")
    return config, report


def _moves(body: dict[str, Any], default_deed_uid: str | None = None) -> list[dict[str, Any]]:
    raw = body.get("moves", body.get("staged_moves"))
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="request body must contain a moves array")
    result = []
    for move in raw:
        if not isinstance(move, dict):
            result.append(move)
            continue
        copied = dict(move)
        if default_deed_uid and not copied.get("deed_uid"):
            copied["deed_uid"] = default_deed_uid
        result.append(copied)
    return result


def _staged_worksites(body: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate the unsigned worksite overlay carried with an operation preview."""
    raw = body.get("staged_worksites", body.get("staged_worksite"))
    if raw in (None, [], {}):
        return []
    entries = [raw] if isinstance(raw, dict) else raw
    if not isinstance(entries, list) or len(entries) > 50:
        raise HTTPException(status_code=400, detail="staged_worksites must be a list of at most 50 objects")
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise HTTPException(status_code=400, detail="every staged worksite must be an object")
        deed_uid = entry.get("deed_uid")
        target = entry.get("target", entry.get("worksite_type"))
        if not isinstance(deed_uid, str) or not deed_uid or len(deed_uid) > 256:
            raise HTTPException(status_code=400, detail="staged worksite deed_uid must be a non-empty string of at most 256 characters")
        if not isinstance(target, str) or not target or len(target) > 32:
            raise HTTPException(status_code=400, detail="staged worksite target must be a non-empty string of at most 32 characters")
        result.append({"deed_uid": deed_uid, "target": target})
    return result


def _require_capture_provenance(body: dict[str, Any], moves: list[dict[str, Any]], report: dict[str, Any]) -> None:
    """: every stake/replace preview -- whatever UI origin staged it -- must say
    which board read it was prepared from (`capture_generated_at`), and is refused when
    the server holds a newer capture than that read. Before this, only the optional
    combine stamp was checked, so the ordinary picker route was ungated."""
    if not any(isinstance(move, dict) and move.get("action") in {"stake", "replace"} for move in moves):
        return
    captured_at = body.get("capture_generated_at")
    if not captured_at:
        raise HTTPException(status_code=409, detail="This stake needs a fresh board read; reload the board before continuing.")
    snapshot_at = report.get("generated_at") if isinstance(report, dict) else None
    try:
        snapshot_is_newer = capture_freshness.capture_is_newer_than(snapshot_at, captured_at)
    except capture_freshness.ValidationError as exc:
        raise HTTPException(status_code=409, detail="This stake's board freshness could not be verified; reload the board before continuing.") from exc
    if snapshot_is_newer:
        # coded so the page adopts the newer capture and re-prepares the preview
        # itself; the user never sees this as a "reload" refusal.
        raise HTTPException(status_code=409, detail={
            "code": "capture_superseded",
            "message": "This stake was prepared from an older board read; the board is updating.",
            "snapshot_generated_at": snapshot_at,
        })


def _touched_deeds(moves: list[Any], staged_worksites: list[dict[str, Any]], report: dict[str, Any]) -> list[str]:
    """: every deed a staged batch reads -- the plots it changes, staged worksites, and the plot a
    staged card currently sits on (a stake/replace moves it off that plot). Only deeds the board lists."""
    known = {str(plot.get("deed_uid")) for plot in report.get("plots", []) if plot.get("deed_uid")}
    touched = {str(entry["deed_uid"]) for entry in staged_worksites}
    refs: set[str] = set()
    for move in moves:
        if not isinstance(move, dict):
            continue
        if move.get("deed_uid"):
            touched.add(str(move["deed_uid"]))
        refs.update(str(move[key]) for key in ("asset_ref", "evict_asset_ref") if move.get(key))
    for key in ("workers", "bonus_assets"):
        for row in report.get(key, []) or []:
            if str(row.get("asset_ref")) in refs and row.get("stake_ref_uid"):
                touched.add(str(row["stake_ref_uid"]))
    # After a confirmed removal only the plots are read again: the collection still names the old plot, so that plot is asked too.
    touched.update(place for card in report.get("cards") or [] if str(card.get("asset_ref")) in refs and (place := runi_place_in_collection(card)))
    return sorted(touched & known)


def _pending_plot_partition(moves, staged_worksites, report, pending):
    """Keep a cross-plot move together when either end awaits worker detail."""
    sources = {}
    for family in ("workers", "bonus_assets"):
        for row in report.get(family, []) or []:
            if row.get("asset_ref") and row.get("stake_ref_uid"):
                sources[str(row["asset_ref"])] = str(row["stake_ref_uid"])
    ready_moves, excluded = [], []
    for index, move in enumerate(moves):
        refs = (move.get("asset_ref"), move.get("evict_asset_ref")) if isinstance(move, dict) else ()
        affected = {str(move.get("deed_uid"))} if isinstance(move, dict) else set()
        affected.update(sources[str(ref)] for ref in refs if ref and str(ref) in sources)
        if affected & pending:
            excluded.append({**move, "index": index, "reason": "Waiting for this plot's worker details. Ceres will check again."})
        else:
            ready_moves.append((index, move))
    ready_worksites, parked = [], []
    labels = {str(row.get("deed_uid")): plot_label(row.get("plot") or (row.get("facts") or {}).get("plot")) or "this plot"
              for row in report.get("plots", [])}
    for entry in staged_worksites:
        if entry["deed_uid"] in pending:
            parked.append({"deed_uid": entry["deed_uid"], "reason": f"Waiting for worker details on {labels.get(entry['deed_uid'], 'this plot')}. Ceres will check again."})
        else:
            ready_worksites.append(entry)
    return ready_moves, excluded, ready_worksites, parked


def _preview(deed_uid: str | None, body: dict[str, Any], request: Request, player: str | None):
    account = player_for_request(request, player)
    config, stored = _snapshot(request, account)
    try:
        report = capture_mod.load_card_pool(dict(stored))
    except LookupError as exc:
        raise HTTPException(status_code=409, detail={
            "code": "collection_incomplete",
            "message": str(exc),
        }) from exc
    moves = _moves(body, deed_uid)
    staged_worksites = _staged_worksites(body)
    _require_capture_provenance(body, moves, report)
    # Capture-freshness gate for the worker-tile "combine idle copies, then stake the
    # survivor" flow -- the client already knows the combine's own verified timestamp
    # and sends it straight through; this refuses staging a stake from a snapshot that
    # predates that combine (Cooling/restake gate, `ceres/capture_freshness.py`).
    combine_verified_at = body.get("combine_verified_at")
    if combine_verified_at:
        capture_at = report.get("generated_at") if isinstance(report, dict) else None
        try:
            fresh = bool(capture_at) and capture_freshness.capture_is_newer_than(capture_at, combine_verified_at)
        except capture_freshness.ValidationError as exc:
            logger.warning("combine freshness check failed for %s: %s", account, exc)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not fresh:
            logger.warning("stale capture after combine for %s", account)
            raise HTTPException(status_code=409, detail="This card was combined after the board read; reload the board before continuing.")
    # ( "Fresh read before every signature"; "We ask the API or we have no
    # data"; ): every staged plot is read live from the game for this request, in memory
    # only. No answer yet -> a coded 503 the page re-asks silently; no text, no stored fallback.
    touched = _touched_deeds(moves, staged_worksites, report)
    if touched:
        live = capture_mod.read_plots_live(config, account, touched, stored)
        if live["failed"]:
            raise HTTPException(status_code=503, detail={"code": "live_read_pending"})
        try:
            report = place_runis_by_live_plots(capture_mod.load_card_pool(live["report"]), live.get("read"))
        except LookupError as exc:
            raise HTTPException(status_code=409, detail={
                "code": "collection_incomplete",
                "message": str(exc),
            }) from exc
        pending_details = [
            uid for uid in touched
            if any(str(plot.get("deed_uid")) == uid and (plot.get("asset_fetch") or {}).get("worker_detail_pending")
                   for plot in report.get("plots", []))
        ]
    pending = set(pending_details) if touched else set()
    ready_moves, waiting_moves, ready_worksites, waiting_worksites = _pending_plot_partition(
        moves, staged_worksites, report, pending,
    )
    try:
        if ready_moves or ready_worksites:
            preview = build_preview(
                report, [move for _, move in ready_moves], account=account, config=config,
                details_by_id=load_details_by_id(), staged_worksites=ready_worksites, app=app_identity(),
            )
            for entry in preview["excluded_moves"]:
                if isinstance(entry.get("index"), int) and entry["index"] >= 0:
                    entry["index"] = ready_moves[entry["index"]][0]
            for chunk in preview.get("chunks", ()):
                for part in chunk.get("moves", ()):
                    part["index"] = ready_moves[part["index"]][0]
        else:
            preview = {"account": account, "key_tier": "Posting", "operation_count": 0,
                       "chunk_count": 0, "chunks": [], "operations": None, "hazards": [], "notices": [],
                       "excluded_moves": [], "combined_worksite_deeds": [], "parked_worksites": [],
                       "notice_catalog": notice_catalog()}
        preview["excluded_moves"].extend(waiting_moves)
        preview["parked_worksites"].extend(waiting_worksites)
        preview["waiting_plot_deeds"] = sorted(pending)
        return preview
    except PreviewValidationError as exc:
        # exc.errors and str(exc) are both authored by build_preview's own move validation
        # (per-move reasons) -- domain refusal text, not exception internals.
        logger.warning("preview validation failed for %s: %s", account, exc)
        errors = [
            {**error, "index": ready_moves[error["index"]][0]}
            if isinstance(error.get("index"), int) and 0 <= error["index"] < len(ready_moves)
            else error
            for error in exc.errors
        ]
        if errors and all(error.get("code") == "asset_absent" for error in errors):
            # the live read shows a staged card is no longer where the plan put it -- the
            # page marks those changes as no longer valid (kept-plan path); no raw text.
            raise HTTPException(status_code=409, detail={
                "code": "plan_changed",
                "moves": sorted({error["index"] for error in errors if isinstance(error.get("index"), int) and error["index"] >= 0}),
            }) from exc
        raise HTTPException(status_code=409, detail={"message": str(exc), "errors": errors}) from exc
    except LandOpError as exc:
        # LandOpError's message is always authored in this codebase (fides_land/ops.py
        # op_preview.py) -- a domain refusal reason, never a wrapped external exception.
        logger.warning("operation construction refused for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=f"operation construction refused: {exc}") from exc
    except ValueError as exc:
        logger.warning("operation preview request rejected for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/op-preview")
def op_preview(body: dict[str, Any], request: Request, player: str | None = None):
    with run_scope(ROOT_CAUSES["op_preview"], phase="preview", sink=getattr(request.app.state, "mnemosyne_writer", None)):
        return JSONResponse(content=_preview(None, body, request, player))


@router.post("/api/plots/{deed_uid}/op-preview")
def plot_op_preview(deed_uid: str, body: dict[str, Any], request: Request, player: str | None = None):
    with run_scope(ROOT_CAUSES["plot_op_preview"], phase="preview", sink=getattr(request.app.state, "mnemosyne_writer", None)):
        return JSONResponse(content=_preview(deed_uid, body, request, player))


@router.post("/api/plots/{deed_uid}/worksite-preview")
def plot_worksite_preview(deed_uid: str, body: dict[str, Any], request: Request, player: str | None = None):
    with run_scope(ROOT_CAUSES["plot_worksite_preview"], phase="preview", sink=getattr(request.app.state, "mnemosyne_writer", None)):
        return _plot_worksite_preview(deed_uid, body, request, player)


def _building_region_inventory(account: str, region_uid: str) -> dict | None:
    from .routes_harvest import _balances
    regional, _issue = _balances(account, fresh=True, inflight=True)
    return ((regional or {}).get(region_uid) or {}).get("balances")


@router.get("/api/building-box-balance")
def building_box_balance(request: Request, player: str | None = None):
    from .land199 import active as land199_active
    from .routes_wallet import _balances

    if not land199_active():
        raise HTTPException(status_code=404, detail="Building previews are disabled")
    client_limits.limit(request, "plot_read")
    account = player_for_request(request, player)
    try:
        boxes = [row for row in _balances(account) if row.get("token") == "BIB"]
        available = float(boxes[0]["balance"]) if boxes else 0
        if len(boxes) > 1 or not math.isfinite(available) or available < 0:
            raise ValueError("invalid building box balance")
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Building in a Box balance unavailable") from exc
    return JSONResponse({"available": available}, headers={"Cache-Control": "no-store"})


def _work_order_wallet_balance(account):
    rows = SplinterlandsClient(timeout=10, retries=1).balances(account).data
    if not isinstance(rows, list):
        return lambda _symbol: None

    def balance(symbol):
        matches = [row for row in rows if isinstance(row, dict)
                   and row.get("player") == account and row.get("token") == symbol]
        if len(matches) > 1:
            return None
        try:
            value = float(matches[0]["balance"]) if matches else 0
            return value if math.isfinite(value) and value >= 0 else None
        except (ValueError, KeyError, TypeError):
            return None
    return balance


@router.post("/api/plots/{deed_uid}/work-order-plan")
def work_order_plan(deed_uid: str, body: dict[str, Any], request: Request, player: str | None = None):
    from . import land199
    from .work_order_plan import plan_work_orders

    if not land199.active():
        raise HTTPException(status_code=404, detail="Work order planning is unavailable")
    client_limits.limit(request, "preview")
    account = player_for_request(request, player)
    _config, report = _snapshot(request, account)
    plot = next((p for p in report.get("plots", []) if p.get("deed_uid") == deed_uid), None)
    if not plot or not isinstance(body.get("body"), dict):
        raise HTTPException(status_code=422, detail="Choose a goal on one of your plots.")
    kind = body.get("kind")
    goal = body["body"]
    region = (goal.get("source_region_uid") if kind == "order" else None) or (plot.get("facts") or {}).get("region")
    if not isinstance(region, str):
        raise HTTPException(status_code=422, detail="The goal's source region is unavailable.")
    regional = _building_region_inventory(account, region)
    land = LandClient(timeout=8, retries=1)
    try:
        active = land.building_work_orders(account)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not read the live work order queue.") from exc

    wallet = None

    def wallet_balance(symbol):
        nonlocal wallet
        if wallet is None:
            try:
                wallet = _work_order_wallet_balance(account)
            except Exception:
                wallet = lambda _symbol: None
        return wallet(symbol)

    queue_cache = {}
    queue_read_limit = 32
    skipped_queues = set()

    def read_plot_queue(plot_id):
        try:
            return land.building_work_orders(None, plot_id=plot_id)
        except Exception:
            return None

    def queues(plot_ids):
        missing = sorted(plot_ids - queue_cache.keys())
        if missing:
            budget = max(0, queue_read_limit - len(queue_cache))
            to_read, skipped = missing[:budget], missing[budget:]
            skipped_queues.update(skipped)
            if to_read:
                with ThreadPoolExecutor(max_workers=min(4, len(to_read))) as pool:
                    queue_cache.update(zip(to_read, pool.map(read_plot_queue, to_read)))
        return {plot_id: queue_cache.get(plot_id) for plot_id in plot_ids}

    try:
        board = project_board(report, load_details_by_id(), lean=True)
        rates = {row["deed_uid"]: row["building"]["pp_per_hour"] for row in board["plots"]
                 if row.get("building") and row.get("is_construction") is not True and (row["building"].get("pp_per_hour") or 0) > 0
                 and math.isfinite(row["building"]["pp_per_hour"])}
        now = datetime.now(timezone.utc)
        args = (report, deed_uid, account, kind, goal, regional, wallet_balance, active)
        plan = plan_work_orders(*args, rates=rates, queues=queues, now=now)
        if plan["steps"] and rates:
            split = plan_work_orders(*args, rates=rates, queues=queues, parallel=True, now=now)
            split_time, single_time = split["eta_seconds"], plan["eta_seconds"]
            if split["steps"] != plan["steps"] and (
                split_time is None or single_time is None or split_time < single_time
            ):
                plan["parallel"] = split
        if skipped_queues:
            plan["queue_read_limit"] = queue_read_limit
        if any(queue is None for queue in queue_cache.values()):
            plan["queue_estimates_incomplete"] = True
    except (LandOpError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return JSONResponse(plan, headers={"Cache-Control": "no-store"})


@router.post("/api/plots/{deed_uid}/building-preview")
def plot_building_preview(deed_uid: str, body: dict[str, Any], request: Request, player: str | None = None):
    from .land199 import active as land199_active
    if not land199_active():
        raise HTTPException(status_code=404, detail="Land 1.99 building previews are disabled")
    account = player_for_request(request, player)
    _config, report = _snapshot(request, account)
    try:
        action = body.get("action", "construct")
        if action in ("place", "claim"):
            preview = build_work_order_preview(report, deed_uid, account=account, action=action, body=body, app=app_identity())
            if action == "place":
                src = preview["source_region_uid"]
                costs = preview.pop("order_cost")
                regional = _building_region_inventory(account, src) if src else None
                wallet_balance = lambda _symbol: None
                if any(cost["type"] == "PB" for cost in costs):
                    try:
                        wallet_balance = _work_order_wallet_balance(account)
                    except Exception:
                        logger.warning("work order wallet balances unavailable")
                funding = material_funding(costs, wallet_balance, regional)
                preview["order_funding"] = funding
                preview["order_ready"] = all(item["shortfall"] == 0 for item in funding)
                if not preview["order_ready"]:
                    preview.update(chunks=[], operations=[], operation_count=0, chunk_count=0)
            return JSONResponse(content=preview)
        preview = build_building_preview(
            report, deed_uid, account=account, bldg_type=body.get("bldg_type"),
            target_level=body.get("target_level"), time_crystals=body.get("time_crystals", 0),
            specialization=body.get("specialization"), bib=body.get("bib"), app=app_identity())
        try:
            rows = SplinterlandsClient(timeout=10, retries=1).balances(account).data
            if not isinstance(rows, list):
                raise ValueError("missing balances")

            def balance_for(symbol):
                matches = [row for row in rows if isinstance(row, dict) and row.get("player") == account and row.get("token") == symbol]
                if len(matches) > 1:
                    raise ValueError("duplicate balance")
                value = float(matches[0]["balance"]) if matches else 0
                if not math.isfinite(value) or value < 0:
                    raise ValueError("invalid balance")
                return value

            staking = _worksite_client.deed_staking(deed_uid).data["data"]
            preview["dec_funding"] = building_dec_funding(staking, balance_for("DEC"), preview["construction_cost"])
            regional = _building_region_inventory(account, preview["region_uid"]) if any(
                cost["type"] == "LR" for cost in preview["construction_cost"]
            ) else None
            preview["material_funding"] = building_material_funding(preview, balance_for, regional)
            blockers = []
            reported_cap = staking.get("foreman_base_pp_cap")
            preview["requires_foreman"] = not (type(reported_cap) in (int, float)
                                                and math.isfinite(reported_cap) and reported_cap > 0)
            if preview["requires_foreman"]:
                # An unbuilt plot can report zero building capacity before it has a
                # building. Confirm eligibility from the actual staked worker slots.
                live_report = capture_mod.expand_plot(_config, account, deed_uid)
                live_plot = project_single_plot(live_report, deed_uid, load_details_by_id()) or {}
                powered_slots = (live_plot.get("capacity") or {}).get("powered_slots") or 0
                preview["requires_foreman"] = not any(
                    worker.get("foreman_cap", 0) and worker["foreman_cap"] > 0
                    and type(worker.get("slot")) is int and 1 <= worker["slot"] <= powered_slots
                    for worker in live_plot.get("workers") or ()
                )
            if preview["requires_foreman"]:
                blockers.append("Stake an eligible Foreman before starting construction.")
            if staking.get("is_runi_staked") is True:
                blockers.append("Remove the Runi before starting construction.")
            preview["construction_blockers"] = blockers
            preview["construction_ready"] = (preview["dec_funding"]["ready"] and not blockers
                                             and all(item["shortfall"] == 0 for item in preview["material_funding"]))
        except LandOpError:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Live plot stake or construction balances are unavailable. Try the review again.") from exc
        if not preview["construction_ready"]:
            preview.update(chunks=[], operations=[], operation_count=0, chunk_count=0)
        return JSONResponse(content=preview)
    except LandOpError as exc:
        logger.warning("building operation refused for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=f"operation construction refused: {exc}") from exc
    except ValueError as exc:
        logger.warning("building operation request rejected for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _plot_worksite_preview(deed_uid: str, body: dict[str, Any], request: Request, player: str | None = None):
    """ Phase 4 -- builds the single worksite-change op for `deed_uid`. Body:
    `{target: "research", time_crystals: 0}`. Never broadcasts; the response is the same
    shape `build_preview` returns for card moves (`account`/`chunks`/`operations`/`notices`)
    so the frontend's existing review rendering pattern applies unchanged."""
    from . import land199

    config = request.app.state.ceres_config
    account = player_for_request(request, player)
    _config, report = _snapshot(request, account)
    if body.get("action") in ("complete", "cancel"):
        # the stored capture can predate the countdown finishing (the build
        # completed while the page was already open), so the readiness check itself is
        # re-run against a fresh worksite read rather than the board's own snapshot.
        try:
            payload = _worksite_client.active_project(deed_uid).data
            worksite_override = payload.get("data") if isinstance(payload, dict) else {}
            if worksite_override is None:
                worksite_override = {}
            live_worker_slots = None
            if body["action"] == "complete" and land199.active():
                assets = _worksite_client.assets(deed_uid).data
                cards = assets.get("data", {}).get("cards") if isinstance(assets, dict) else None
                if not isinstance(cards, list):
                    raise ValueError("worker slots missing from the live response")
                live_worker_slots = [int(card["slot"]) for card in cards]
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"live worksite read unavailable ({type(exc).__name__}); try again") from exc
        try:
            builder = build_worksite_cancel_preview if body["action"] == "cancel" else build_worksite_completion_preview
            completion_args = {"live_worker_slots": live_worker_slots} if body["action"] == "complete" else {}
            return JSONResponse(content=builder(report, deed_uid, account=account, app=app_identity(), worksite_override=worksite_override, **completion_args))
        except LandOpError as exc:
            logger.warning("worksite completion refused for %s: %s", account, exc)
            raise HTTPException(status_code=400, detail=f"operation construction refused: {exc}") from exc
        except ValueError as exc:
            logger.warning("worksite completion request rejected for %s: %s", account, exc)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    target = body.get("target")
    if not isinstance(target, str) or not target:
        raise HTTPException(status_code=400, detail="target is required")
    time_crystals = body.get("time_crystals", 0)
    if type(time_crystals) is not int:
        raise HTTPException(status_code=400, detail="time_crystals must be an integer")
    try:
        return JSONResponse(content=build_worksite_preview(
            report, deed_uid, target, account=account, app=app_identity(), time_crystals=time_crystals,
        ))
    except LandOpError as exc:
        # LandOpError from build_worksite_preview is a domain refusal (e.g. the zero-PP
        # no-power-source reason and its remedy, from worksite_swap.py's swap_eligibility)
        # authored user-facing copy, never a wrapped exception -- must reach the player.
        logger.warning("worksite operation construction refused for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=f"operation construction refused: {exc}") from exc
    except ValueError as exc:
        logger.warning("worksite preview request rejected for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _expected_ops(raw_operations: Any) -> list[Op]:
    if not isinstance(raw_operations, list) or not raw_operations:
        raise ValueError("operations must be a non-empty Keychain operations array")
    if len(raw_operations) > MAX_VERIFY_OPERATIONS:  # S10 / L1-02: the verifier compares every nonce with every other
        raise ValueError("too many operations to verify in one request")
    expected: list[Op] = []
    for raw in raw_operations:
        if not isinstance(raw, list) or len(raw) != 2 or raw[0] != "custom_json" or not isinstance(raw[1], dict):
            raise ValueError("operations contain an unsupported Keychain operation")
        payload = raw[1]
        raw_json = payload.get("json")
        parsed = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
        if not isinstance(parsed, dict):
            raise ValueError("custom_json operation has invalid JSON payload")
        expected.append(Op(
            operation_id=payload.get("id", ""),
            required_auths=list(payload.get("required_auths", [])),
            required_posting_auths=list(payload.get("required_posting_auths", [])),
            json_payload=parsed,
        ))
    return expected


# The caller supplies the retry count because this endpoint is stateless; escalation never alters the verdict.
def _verification_attempt(body: dict[str, Any]) -> int:
    value = body.get("verification_attempt", 1)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise HTTPException(status_code=400, detail="verification_attempt must be a positive integer")
    return value


@router.post("/api/op-inclusion")
def op_inclusion(body: dict[str, Any], request: Request, player: str | None = None):
    """Cheap inclusion-only probe; domain verification stays on `/api/op-verify`."""
    client_limits.limit(request, "verify")
    account = player_for_request(request, player)
    tx_id = body.get("tx_id")
    if tx_id is None:
        return JSONResponse(content=_request_identity_inclusion(account, body))
    if not isinstance(tx_id, str) or not tx_id:
        raise HTTPException(status_code=400, detail="tx_id is required")
    from .routes_confirm import charge_account_read
    if not charge_account_read(request, account, "V"):
        return JSONResponse(content={"included": None, "block_num": None})
    transaction, reason_kind = get_transaction(tx_id)
    block_num = transaction.get("block_num") if transaction else None
    included = True if block_num is not None else False if reason_kind == "not_found" else None
    # Fix round 4 (astra-review-r4 : the first node could not answer at all (unreachable, history plugin off)
    # the same failover as a "not found": the next nodes are asked for inclusion and, past the lifetime, for the proof.
    if not included:
        # A bare "not found" from one node is never "never sent" ( fix round 3, astra-review-r3 N3, aletheia
        # verdict-r3 L4). Ages are the SERVER's own (fix round 2): the moment this attempt's wallet request was known
        # closed, or this server's first sight of the id (an id exists only after signing), whichever is earlier
        # neither is ever before the signing, so anchor + Hive's longest lifetime is no earlier than the real
        # expiration. The proof is Hive's own: one node, in failover order, reports the id unknown AND that expiration
        # bound `expired_irreversible` (transaction_status_api). That plugin only tracks recent blocks, so the proof
        # also needs this attempt's confirmed PRE-SIGN begin (the earliest moment it could have been included) within
        # KNOWN_ID_PROOF_DEPTH_S; otherwise the answer stays unknown (pending), never "absent".
        from .routes_confirm import ledger_attempt, tx_first_seen
        facts = ledger_attempt(request, account, body.get("intent"), body.get("begin_token")) if body.get("intent") is not None else None
        first_seen = tx_first_seen(request, account, tx_id)
        closed_at = (facts or {}).get("closed_at")
        anchor = min(closed_at, first_seen) if closed_at is not None else first_seen
        begin_at = (facts or {}).get("begin_at")
        now = time.time()
        included = None
        admission = BY_ID_ADMIT.set(lambda: charge_account_read(request, account, "V"))
        try:
            if now - anchor >= TX_ABSENCE_GRACE_SECONDS and begin_at is not None and now - begin_at <= KNOWN_ID_PROOF_DEPTH_S:
                bound = datetime.fromtimestamp(anchor + TX_LIFETIME_SECONDS, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
                status, chain_block = known_transaction_status(tx_id, bound)
            elif reason_kind != "not_found":
                status, chain_block = known_transaction_status(tx_id, None)     # inclusion only: never a proof of absence
                status = "unknown" if status == "expired" else status
            else:
                status, chain_block = "unknown", None
        finally:
            BY_ID_ADMIT.reset(admission)
        if status == "expired" and not (facts or {}).get("action_match"):
            included = False
        elif status == "included":
            included, block_num = True, chain_block
    return JSONResponse(content={"included": included, "block_num": block_num})


def _request_identity_inclusion(account: str, body: dict[str, Any]) -> dict[str, Any]:
    # A10 / : no automatic history discovery, even after expiry.
    # A missing transaction id stays unresolved; only known-id lookup is allowed.
    return {"included": None, "block_num": None}


@router.post("/api/op-verify")
def op_verify(body: dict[str, Any], request: Request, player: str | None = None):
    client_limits.limit(request, "verify")  # S10 / L1-01: every upstream-reading verification spends the shared bucket
    # INVARIANT -- the full `state` vocabulary this endpoint can return, and what each
    # means. A caller must treat any string it does not recognise as "not confirmed yet
    # check again", never as failure -- new states may be added here over time.
    # domain-confirmed -- the domain re-read affirmatively matches. Terminal success.
    # domain-mismatch -- the operation payload is structurally malformed. A genuine
    # problem, never asserted from a stale or missing read.
    # domain-pending -- evidence was obtained but does not yet read back the
    # expected value (e.g. a worksite `project_type` hasn't caught
    # up). It remains unconfirmed and carries an escalation threshold.
    # domain-not-applied -- a chain-verified stake/unstake has a live domain read that
    # does not show the effect. makes this terminal failure
    # worksite changes remain `domain-pending`.
    # domain-could-not-verify -- no usable evidence could be obtained at all (fetcher
    # missing, fetch raised, or upstream had nothing to compare
    # against). Genuinely unknown -- never success, never mismatch.
    # game-refused -- Splinterlands rejected the broadcast and supplied its own
    # refusal sentence. Terminal failure; never re-arm the move.
    # chain_absent -- the broadcast itself is not yet (or never) observed on
    # chain; see `chain.evidence.reason_kind` for why.
    # A stale post-broadcast read remains pending for operation families with a real propagation
    # lifecycle; chain-verified stake/unstake absence is converted to the terminal state above.
    config = request.app.state.ceres_config
    account = player_for_request(request, player)
    tx_id = body.get("tx_id")
    if not isinstance(tx_id, str) or not tx_id:
        raise HTTPException(status_code=400, detail="tx_id is required")
    try:
        expected = _expected_ops(body.get("operations"))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        # These are shape complaints about the caller's own submitted `operations` array
        # (e.g. "operations contain an unsupported Keychain operation") -- not server
        # internals, safe to echo back to whoever is debugging their own request.
        logger.warning("verification operations rejected for %s: %s", account, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raw_operations = body["operations"]
    verification_attempt = _verification_attempt(body) if "verification_attempt" in body else None
    with run_scope(
        "verification", sink=getattr(request.app.state, "mnemosyne_writer", None),
        operation_key=operation_digest(account, tx_id), verification_attempt=verification_attempt,
    ):
        started = time.monotonic()
        try:
            with _PLAN_COMBINE_VERIFY_LOCK if body.get("plan_combine") is True else nullcontext():
                response = _verify_validated(config, account, tx_id, expected, raw_operations, verification_attempt, plan_combine=body.get("plan_combine") is True, recovery=body.get("combine_recovery"))
        except Exception:
            record_verification(account=account, tx_id=tx_id, attempt=verification_attempt,
                                elapsed_ms=(time.monotonic() - started) * 1000,
                                operation_count=len(expected), error=True)
            raise
        record_verification(account=account, tx_id=tx_id, attempt=verification_attempt,
                            elapsed_ms=(time.monotonic() - started) * 1000,
                            operation_count=len(expected), outcome=json.loads(response.body))
        return response


def _observed_call(phase, callback, *args, **kwargs):
    with phase_scope(phase):
        return callback(*args, **kwargs)


def _game_rows_at_hive_positions(game: dict[str, Any], positions: list[int]) -> dict[str, Any]:
    """: the verdict numbers game operations densely; give each row the position of its operation in the signed
    transaction (`index`), keeping the game numbering as `game_index`. Identity when every operation is a game op. No calls."""
    if positions == list(range(len(positions))):
        return game
    evidence = dict(game.get("evidence") or {})
    for key in ("operations", "op_outcomes", "refused"):
        rows = evidence.get(key)
        if isinstance(rows, list):
            evidence[key] = [{**row, "game_index": row["index"], "index": positions[row["index"]]}
                             if isinstance(row, dict) and isinstance(row.get("index"), int) and 0 <= row["index"] < len(positions)
                             else row for row in rows]
    return {**game, "evidence": evidence}


def _verify_validated(config, account, tx_id, expected, raw_operations, verification_attempt, *, plan_combine=False, recovery=None):
    plan_nonce = expected[0].json_payload.get("n") if plan_combine and len(expected) == 1 and expected[0].operation_id == COMBINE_OP_ID else None
    if plan_nonce:
        saved = combine_evidence.load_plan_result(config, plan_nonce, account=account, tx_id=tx_id, operations=raw_operations)
        if saved:
            return JSONResponse(content=saved)
    chain = _observed_call("chain", verify_chain, expected, tx_id)
    # the game files one record per Splinterlands game operation (`sm_*`) -- the bare id for the first
    # `<tx>-1`, `<tx>-2` ... for the following ones; another custom_json gets no record and is not counted.
    game_positions = [index for index, op in enumerate(expected) if str(op.operation_id).startswith("sm_")]
    expected_nonces = [
        expected[index].json_payload["n"]
        for index in game_positions
        if isinstance(expected[index].json_payload, dict) and expected[index].json_payload.get("n") is not None
    ]
    if len(tx_id) == 40 and all(character in "0123456789abcdefABCDEF" for character in tx_id):
        try:
            game = _observed_call(
                "game_verdict", game_verdict,
                tx_id,
                op_count=len(game_positions),
                expected_nonces=expected_nonces,
                account=account,
            )
            game = _game_rows_at_hive_positions(game, game_positions)
        except Exception as exc:
            logger.warning("game verdict lookup failed unexpectedly for tx %s (%s): %s", tx_id, account, exc)
            game = {"status": "game_unknown", "evidence": {"reason": "game verdict lookup failed; retry later"}}
    else:
        game = {
            "status": "game_unknown",
            "evidence": {
                "reason": "transaction id is not a 40-character game lookup id",
                "lookup_attempted": False,
            },
        }

    is_combine_batch = bool(expected) and all(op.operation_id == COMBINE_OP_ID for op in expected)
    is_stake_change_batch = bool(expected) and all(op.operation_id == CUSTOM_JSON_ID for op in expected)
    evidence = None if is_combine_batch else capture_mod.MnemosyneEvidence(account, attempt=verification_attempt)

    def fetch_assets(deed_uid: str) -> dict[str, Any]:
        if evidence is None:
            return capture_mod.fetch_land_assets(config, account, deed_uid)
        return evidence.assets(deed_uid).data

    def fetch_worksite(deed_uid: str) -> dict[str, Any] | None:
        if evidence is None:
            return capture_mod.fetch_worksite_facts(config, account, deed_uid)
        return evidence.worksite_facts(deed_uid)

    # THE FIX for the 500-on-the-happy-path bug (2026-08-24, verified against a real
    # confirmed batch): `check_domain` consumes body-form op dicts (each
    # with its own "json"/"id"/etc. keys, `raw_op.get("json")`), NOT the Keychain pair
    # form `["custom_json", {...}]` that `raw_operations` is validated to be by
    # `_expected_ops` above. Passing the pair form straight through raised
    # `AttributeError: 'list' object has no attribute 'get'`, unhandled -> HTTP 500
    # `domain-confirmed` was unreachable. Unwrap to the body dicts here.
    # Run the domain check regardless of chain status -- previously an early return on
    # `chain.status != "chain_verified"` meant the AUTHORITATIVE check (a live re-read of
    # actual game state, independent of Hive RPC indexing entirely -- the internal rules) never
    # even ran when the chain check merely raced the mempool. A `chain_absent` +
    # `domain_verified` pair is a CONFIRMATION, not a failure: in the reported case
    # domain verification would have succeeded immediately had it been allowed to run.
    # Guarded against an unexpected exception (a genuine network failure fetching
    # `/land/stake/deeds/{uid}/assets`, not the LandDomainVerificationError `check_domain`
    # already handles per-op) so this newly-unconditional call cannot become a NEW 500.
    # KNOWN, DELIBERATE POLICY DIVERGENCE (2026-08-24, not an oversight): this
    # ad-hoc path bypasses `fides.ledger.Ledger`
    # entirely and lets `domain_verified` stand regardless of chain status, per this
    # project's real-money semantics -- a `custom_json` landing on-chain proves nothing, only a
    # re-read of game state does. `fides/ledger.py`'s `Ledger.advance_with_domain_check()`
    # does NOT share this policy: it structurally requires `chain_verified` before it will
    # run a domain check at all. If a future Ledger-mediated consumer wants this route's
    # behavior, it needs its own bypass -- do not assume the two paths agree.
    # DISPATCH BY OPERATION FAMILY ( fix): a real `sm_combine_cards` payload
    # (`{"cards": [...], "app": ..., "n": ...}`) has no `deed_uid` and no `op` field
    # routing it through `LandVerificationSpec` unconditionally hit that spec's "op has
    # no deed_uid" mismatch branch and reported a SUCCESSFUL combine as domain-mismatch
    # every time, deterministically. A batch made entirely of `sm_combine_cards` ops goes
    # to `fides_cards.verify.CardVerificationSpec` instead; everything else (worker moves
    # worksite changes, Runi/Totem/Power Core stake changes) is unchanged and still goes
    # through `LandVerificationSpec`. This project's ops are never mixed-family in one
    # batch in practice (each call site builds one family at a time), so "all ops share
    # the combine id" is the correct and sufficient test -- a genuinely mixed batch falls
    # through to the land path unchanged, which already reports "op has no deed_uid" for
    # the combine op in it, same as before this fix (a mixed batch was never observed and
    # is not this IR's defect).
    combine_nonce: str | None = None
    try:
        # Several orders, or several settings changes, can share one approval: the game answers for each, and accepted means all.
        direct_building_verdict = {op.operation_id for op in expected} in ({"sm_place_work_order"}, {"sm_set_building_props"}) or len(expected) == 1 and (
            expected[0].operation_id == "sm_claim_work_orders"
            or (expected[0].operation_id == "sm_land_operation"
                and isinstance(expected[0].json_payload, dict)
                and expected[0].json_payload.get("op") == "building_construction")
        )
        if direct_building_verdict:
            # Construction acceptance and slot availability are separate events.
            # Require both the matching chain transaction and the game's own acceptance.
            accepted = chain.get("status") == "chain_verified" and game.get("status") == "game_accepted"
            domain = {"status": "domain_verified" if accepted else "domain_pending",
                      "evidence": {"source": "game_transaction_lookup"}}
        elif is_combine_batch:
            # fix -- a snapshot taken between the combine and this verify call
            # already reflects POST-combine state (the destroyed copies are gone by
            # construction), so `expected_records` can never be correctly derived from
            # `latest_snapshot()` here. Prefer the pre-combine records `/api/combine/build`
            # persisted at the one moment they were still live (keyed by the op's own
            # nonce, round-tripped verbatim by the client) -- see
            # ceres/combine_evidence.py. Only fall back to the stale-by-construction
            # snapshot read when no carried evidence exists at all (nonce missing, file
            # expired, or this route reached directly without a prior /api/combine/build
            # call, as every pre-existing test in this file does).
            for op in expected:
                if isinstance(op.json_payload, dict) and op.json_payload.get("n"):
                    combine_nonce = str(op.json_payload["n"])
                    break
            expected_records = combine_evidence.load(config, combine_nonce, account=account, unresolved=plan_combine) if combine_nonce else None
            if expected_records is None and plan_combine and recovery:
                # A04: verify the build seal, exact inputs and stored expectation.
                expected_records = combine_evidence.recover(config, recovery, account=account, nonce=combine_nonce,
                                                            uids=expected[0].json_payload.get("cards", []))
            if expected_records is None:
                try:
                    pre_combine_report, _ref = capture_mod.latest_snapshot(config, account)
                except Exception as exc:
                    logger.warning("pre-combine snapshot read failed for %s: %s", account, exc)
                    pre_combine_report = None
                if isinstance(pre_combine_report, dict):
                    try:
                        pre_combine_report = capture_mod.load_card_pool(pre_combine_report)
                    except LookupError:
                        pre_combine_report = None
                expected_records = pre_combine_report.get("cards") if isinstance(pre_combine_report, dict) else None

            def fetch_collection() -> Any:
                # A live re-read of the collection, independent of the board snapshot
                # the same "a custom_json landing on-chain proves nothing" principle as
                # LandVerificationSpec's own fetch_assets, just against the card, not the
                # land, endpoint.
                return SplinterlandsClient().collection(account)

            checker = CardVerificationSpec(fetch_collection, expected_records=expected_records, intent=account)
            domain = _observed_call("domain", checker.check_domain, "op-preview", [op[1] for op in raw_operations])
        else:
            checker = LandVerificationSpec(
                fetch_assets, fetch_worksite_facts=fetch_worksite,
                worksite_completion_accepted=game.get("status") == "game_accepted",
                paired_construction_accepted=game.get("status") == "game_accepted",
            )
            if verification_attempt is None:
                domain = _observed_call("domain", checker.check_domain, "op-preview", [op[1] for op in raw_operations])
            else:
                domain = _observed_call(
                    "domain", checker.check_domain,
                    "op-preview", [op[1] for op in raw_operations], verification_attempt=verification_attempt,
                )
            if evidence is not None:
                domain["evidence"] = dict(domain.get("evidence") or {})
                domain["evidence"]["provenance"] = evidence.provenance()
    except Exception as exc:
        logger.warning("domain verification failed unexpectedly for tx %s (%s): %s", tx_id, account, exc)
        domain = {"status": "domain_check_failed", "evidence": {"reason": "domain verification failed; retry later"}}

    if game.get("status") == "game_rejected":
        state = "game-refused"
    elif domain.get("status") == "domain_verified":
        state = "domain-confirmed"
    elif (
        domain.get("status") == "domain_pending"
        and chain.get("status") == "chain_verified"
        and is_stake_change_batch
        and game.get("status") != "game_accepted"
        and (verification_attempt or 0) >= NOT_APPLIED_MIN_ATTEMPTS
        and (age := _inclusion_age_blocks(chain)) is not None
        and age >= NOT_APPLIED_SETTLE_BLOCKS
    ):
        # stake/unstake effects are immediate or absent. Once the matching custom_json
        # is included, settled on the server's chain head, and a second live deed-assets read
        # still lacks the requested effect, waiting would misrepresent a failed operation as
        # propagation. Worksite changes deliberately stay on the pending path because
        # `_check_worksite_change` has a real build lifecycle.
        domain_evidence = dict(domain.get("evidence") or {})
        domain_evidence.update({
            "inclusion_block": chain["evidence"]["block_num"],
            "head_block": chain["evidence"]["head_block"],
            "age_blocks": age,
            "age_seconds": age * 3,
            "attempt": verification_attempt,
        })
        domain["evidence"] = domain_evidence
        state = "domain-not-applied"
    elif domain.get("status") == "domain_pending":
        # The domain re-read came back but does not (yet) match the expected
        # post-broadcast value -- for example a worksite change's `project_type` hasn't
        # caught up yet. Stake/unstake operations with the same evidence were handled
        # above as `domain-not-applied`; this branch preserves the worksite propagation
        # model and the chain-inconclusive pending case.
        state = "domain-pending"
    elif domain.get("status") == "domain_could_not_verify":
        # No usable evidence could be obtained at all (fetcher missing, fetch raised, or
        # the upstream had nothing to compare against) -- genuinely unknown, never
        # reported as either success or mismatch.
        state = "domain-could-not-verify"
    elif domain.get("status") == "domain_check_failed":
        # A failed domain check has no disagreement evidence, so it is unverifiable.
        state = "domain-could-not-verify"
    elif domain.get("status") == "domain_mismatch":
        # Structural mismatch evidence remains a danger verdict even when chain lookup races.
        state = "domain-mismatch"
    else:
        # Chain is still inconclusive (a race, a lookup failure, or a genuine absence
        # `chain.evidence.reason_kind` distinguishes which) AND the domain re-read did not
        # affirmatively confirm either. Report the chain's own status rather than
        # asserting a mismatch we have no domain evidence for.
        state = chain.get("status", "chain_absent")

    refreshed_deeds: list[str] = []
    refresh_errors: list[dict[str, str]] = []
    if state in {"domain-confirmed", "domain-not-applied"}:
        # Reuse the attempt's fresh evidence for every touched deed, then persist one
        # complete report before returning the terminal verdict.
        # LOCAL INVARIANT: a confirmed response returns only after every touched deed is persisted.
        # A worksite-change op carries no singular `deed_uid` -- its touched plots are
        # `deed_uids` (an array, even though Phase 4 only ever stages one) -- so both shapes
        # are collected here, never just the card-move one.
        deed_uids: set[str] = set()
        for op in expected:
            if not isinstance(op.json_payload, dict):
                continue
            single = op.json_payload.get("deed_uid")
            if single:
                deed_uids.add(single)
            for uid in op.json_payload.get("deed_uids") or []:
                if uid:
                    deed_uids.add(uid)
        deed_uids = sorted(deed_uids)
        try:
            if evidence is None and deed_uids:
                raise RuntimeError("land evidence context was not created")
            refreshed_report = {"capture": {"refreshed_deeds": [], "refresh_errors": []}}
            if deed_uids:
                refreshed_report = _observed_call(
                    "post_confirmation_refresh", capture_mod.expand_plots,
                    config, account, deed_uids, evidence=evidence,
                    include_collection=not is_stake_change_batch,
                )
            refreshed_deeds.extend(refreshed_report.get("capture", {}).get("refreshed_deeds", []))
            failed_uids = set(refreshed_report.get("capture", {}).get("refresh_errors", []))
            refresh_errors.extend({"deed_uid": uid, "error": "board refresh failed; retry later"} for uid in sorted(failed_uids))
        except Exception as exc:
            logger.warning("post-broadcast board refresh failed for tx %s (%s): %s", tx_id, account, exc)
            refresh_errors.extend({"deed_uid": uid, "error": "board refresh failed; retry later"} for uid in deed_uids)

    # an accepted combine with one remaining owned input can expose a
    # mismatching result for a placement HOLD. It never upgrades the domain verdict.
    combine_result = None
    combine_observed_at = None
    if plan_combine and is_combine_batch and len(expected) == 1:
        observed = (domain.get("evidence") or {}).get("observed_survivor")
        present_consumed = (domain.get("evidence") or {}).get("present_consumed_uids")
        if (isinstance(observed, dict) and not present_consumed
                and str(observed.get("player") or observed.get("owner") or "").lower() == account.lower()
                and (state == "domain-confirmed" or (chain.get("status") == "chain_verified" and game.get("status") == "game_accepted"))):
            # B02: canonical result facts before returning/caching raw collection data.
            from .combine_chain import canonical_fact
            combine_result = dict(observed)
            for key in ("bcx", "level", "land_base_pp"):
                combine_result[key] = canonical_fact(observed.get(key))
            combine_observed_at = datetime.now(timezone.utc).isoformat()
    combine_refresh: dict[str, Any] | None = None
    if is_combine_batch and (state == "domain-confirmed" or combine_result is not None):
        # A confirmed combine mutates the account's CARD COLLECTION (uid/bcx/level)
        # never plot or worker state directly (combining a card that is currently
        # staked on land is game-blocked, the internal rules), so it carries no `deed_uid` for
        # the land refresh above to key on, and that leaves `deed_uids`
        # empty for a combine batch every time. Since e8ef677a (2026-08-30), the quick
        # capture fetches both the deeds bundle and the whole collection, so it is the
        # appropriate background refresh here; land refresh remains deed-keyed. This
        # response does not block on the quick capture; the
        # client polls `GET /api/capture/status`, same mechanism the existing "Full
        # capture" button already uses, then reloads the board once it lands. If a
        # A read already in flight may have fetched the pre-combine collection, so the
        # confirmed mutation must replace it; the client's poll follows this new read.
        already_running = capture_mod.is_running(account)
        triggered = capture_mod.start_refresh(config, account)
        combine_refresh = {"triggered": triggered, "mode": "quick", "already_running": already_running}
        # The carried evidence has done its job -- discard it rather than let it sit
        # until _MAX_AGE_SECONDS expiry. Best-effort; combine_evidence.discard never raises.
        if combine_nonce and not plan_combine:
            combine_evidence.discard(config, combine_nonce)

    notices = [verification_notice(state, chain=chain, domain=domain, game=game)]
    if domain.get("status") == "domain_check_failed":
        notices.append(verification_notice("domain_check_failed", domain=domain))
    notices.extend(
        format_notice("verification_refresh_failed", context={"reason": item.get("error", "unknown read error")}, reason=item.get("error"))
        for item in refresh_errors
    )
    result = {
        "state": state, "chain": chain, "domain": domain, "game": game,
        "op_results": list((game.get("evidence") or {}).get("operations") or []),
        "op_outcomes": list((game.get("evidence") or {}).get("op_outcomes") or []),
        "refreshed_deeds": refreshed_deeds, "refresh_errors": refresh_errors,
        "combine_refresh": combine_refresh,
        "combine_result": combine_result, "combine_observed_at": combine_observed_at,
        "notices": notices, "notice_catalog": notice_catalog(),
    }
    if plan_nonce and state == "game-refused":
        combine_evidence.discard(config, plan_nonce)
    if plan_nonce and combine_result is not None and (combine_result.get("bcx") or 0) > 0 and (combine_result.get("level") or 0) > 0 and all(type(combine_result.get(key)) in (int, float) and math.isfinite(combine_result[key]) for key in ("bcx", "level", "land_base_pp")):
        try:
            combine_evidence.save_plan_result(config, plan_nonce, account=account, tx_id=tx_id, operations=raw_operations, result=result)
        except OSError:
            logger.warning("Could not retain verified combine result for recovery")
    return JSONResponse(content=result)
