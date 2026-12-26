"""Routes for the rent settings of the player's own buildings: read them, and build one reviewed change.

Everything shown comes from the game at that moment. A change is refused when the settings moved since the player saw them.
"""
from __future__ import annotations

import logging
import math
import os
import statistics
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from fides_land.ops import BUILDING_RENT_LIMITS, MAX_RENT_PERMILLE, LandOpError
from praetoria.land_analysis import LandClient
from praetoria.singleflight import recent

from . import client_limits
from .building_broadcast import build_rent_settings_preview
from .land199_buildings import building_identity
from .routes_board import player_for_request
from .work_order_market import candidate_rows, catalogue

logger = logging.getLogger(__name__)
router = APIRouter()
MAX_BUILDINGS_PER_READ = 14  # one page of the screen
# What the screen calls a setting -> the game's field.
FIELDS = {"rentable": "is_rentable", "fee": "rent_percent", "min_items": "min_items_in_work_order",
          "max_items": "max_items_in_work_order", "max_hours": "max_work_order_hours"}


def rent_settings(building: dict[str, Any] | None) -> dict[str, Any] | None:
    """The five settings, with the fee in thousandths, or None when any of them is missing or malformed."""
    if not building or type(building.get("is_rentable")) is not bool:
        return None
    result: dict[str, Any] = {"rentable": building["is_rentable"]}
    for name, field in FIELDS.items():
        if name == "rentable":
            continue
        value = building.get(field)
        if type(value) not in (int, float) or not math.isfinite(value):
            return None
        result[name] = round(value * 1000) if name == "fee" else int(value)
    return result


def changed_settings(body: Any, now: dict[str, Any]) -> dict[str, Any]:
    """The settings of a request that differ from the game's, each inside the game's own limits."""
    if not isinstance(body, dict) or type(body.get("rentable")) is not bool:
        raise HTTPException(status_code=422, detail="Choose valid rent settings.")
    changes = {name: body.get(name) for name in FIELDS if type(body.get(name)) is not type(now[name]) or body[name] != now[name]}
    if "fee" in changes and (type(body.get("fee")) is not int or not 0 <= body["fee"] <= MAX_RENT_PERMILLE):
        raise HTTPException(status_code=422, detail="Enter a rental fee from 0 to 50%.")
    for name, words in (("min_items", "a minimum from 1 to 100,000 items"), ("max_items", "a maximum from 1 to 100,000 items"),
                        ("max_hours", "24 to 8,760 hours for the longest order")):
        low, high = BUILDING_RENT_LIMITS[FIELDS[name]]
        if name in changes and (type(body.get(name)) is not int or not low <= body[name] <= high):
            raise HTTPException(status_code=422, detail=f"Enter {words}.")
    if ("min_items" in changes or "max_items" in changes) and body["min_items"] > body["max_items"]:
        raise HTTPException(status_code=422, detail="The minimum cannot be above the maximum.")
    return changes


def _own_building(request: Request, account: str, plot_id: Any) -> dict[str, Any]:
    from .routes_op_preview import _snapshot

    _config, report = _snapshot(request, account)
    plot = next((plot for plot in report.get("plots", []) if type(plot_id) is int and (plot.get("facts") or {}).get("plot_id") == plot_id), None)
    facts = (plot or {}).get("facts") or {}
    if facts.get("is_construction") is True or not all(building_identity(facts)):
        raise HTTPException(status_code=422, detail="Choose one of your own finished buildings.")
    return plot


def _require_active() -> None:
    from . import land199

    if not land199.active() or os.environ.get("CERES_RENT_SETTINGS", "on") == "off":
        raise HTTPException(status_code=404, detail="Rent settings are unavailable")


@router.get("/api/rent-settings")
def read_rent_settings(request: Request, plots: str, player: str | None = None):
    """The current settings of up to one page of buildings. A building that could not be read is null."""
    _require_active()
    client_limits.limit(request, "order_market")
    player_for_request(request, player)
    ids = list(dict.fromkeys(plots.split(",")))
    if not 1 <= len(ids) <= MAX_BUILDINGS_PER_READ or not all(item.isascii() and item.isdigit() and 0 < int(item) < 10**9 for item in ids):
        raise HTTPException(status_code=422, detail="Choose valid buildings.")
    client = LandClient(timeout=8, retries=1)

    def read(plot_id: str) -> dict[str, Any] | None:
        try:
            return rent_settings(client.building(int(plot_id)))
        except Exception as exc:
            logger.warning("rent settings unavailable: %s", type(exc).__name__)
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        return JSONResponse({"settings": dict(zip(ids, pool.map(read, ids)))}, headers={"Cache-Control": "no-store"})


def _typical_fee(account: str, building: str) -> int | None:
    """The middle fee of the buildings of this kind that other players rent out now."""
    symbol = next((item["symbol"] for item in catalogue() if item["building"] == building and item["orderable"]), None)
    if symbol is None:
        return None
    rows = candidate_rows(LandClient(timeout=8, retries=1).building_candidates(account, symbol, 1).data, symbol)
    fees = [row["rent_int"] for row in rows if row["rentable"] and row["owner"] not in (None, account) and row["rent_int"] is not None]
    return round(statistics.median(fees)) if fees else None


@router.get("/api/rent-settings/typical-fee")
def typical_fee(request: Request, building: str, player: str | None = None):
    _require_active()
    client_limits.limit(request, "order_market")
    account = player_for_request(request, player)
    try:
        fee = recent(("typical-rent", account, building), lambda: _typical_fee(account, building), 300)
    except Exception as exc:
        logger.warning("typical fee unavailable: %s", type(exc).__name__)
        fee = None  # only a hint
    return JSONResponse({"fee": fee}, headers={"Cache-Control": "no-store"})


def _has_delegated_workers(client: LandClient, deed_uid: str) -> bool:
    payload = client.assets(deed_uid).data
    data = payload.get("data") if isinstance(payload, dict) else None
    cards = data.get("cards") if isinstance(data, dict) else None
    if not isinstance(cards, list):
        raise ValueError("missing cards")
    return any(isinstance(card, dict) and card.get("delegated_to") and card.get("stake_type_uid") in ("STK-LND-WKR", "STK-LND-RUNI") for card in cards)


@router.post("/api/rent-settings/preview")
def preview_rent_settings(body: dict[str, Any], request: Request, player: str | None = None):
    """Read the building again and build the operation with only what changes."""
    _require_active()
    client_limits.limit(request, "preview")
    account = player_for_request(request, player)
    plot = _own_building(request, account, body.get("plot_id"))
    switched_on = isinstance(body.get("settings"), dict) and body["settings"].get("rentable") is True
    client = LandClient(timeout=8, retries=1)
    try:
        now = rent_settings(client.building(body["plot_id"]))
        blocked = bool(now and switched_on and not now["rentable"] and _has_delegated_workers(client, str(plot.get("deed_uid"))))
    except Exception as exc:
        logger.warning("rent settings check failed: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="The game's building settings are unavailable. Try again.") from exc
    if now is None:
        raise HTTPException(status_code=502, detail="The game's building settings are unavailable. Try again.")
    if now != body.get("seen"):
        return JSONResponse({"changed": now}, headers={"Cache-Control": "no-store"})
    changes = changed_settings(body.get("settings"), now)
    if blocked:
        raise HTTPException(status_code=409, detail="The game does not allow renting out while delegated cards work on this plot.")
    try:
        preview = build_rent_settings_preview(account, body["plot_id"], {FIELDS[name]: value for name, value in changes.items()})
    except LandOpError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(preview, headers={"Cache-Control": "no-store"})
