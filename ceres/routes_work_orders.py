"""Routes for the general "New work order" screen: products, stock, buildings, and the review of an order in a rented building.

Orders in the player's own buildings keep using the existing building preview.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from fides_land.ops import LandOpError, valid_work_order_quantity
from praetoria.land_analysis import LAND_ORIGIN, LandClient
from praetoria.singleflight import recent
from praetoria.transport import FixedGetTransport

from . import client_limits
from .building_broadcast import build_rented_order_preview, material_funding
from .routes_board import player_for_request
from .work_order_market import RentalChanged, candidate_rows, catalogue, rental_terms

logger = logging.getLogger(__name__)
router = APIRouter()
CANDIDATE_TTL_SECONDS = 15
PRICE_TTL_SECONDS = 300


def rental_signing_enabled() -> bool:
    """`CERES_ORDER_RENTALS=view` shows rentable buildings and their terms, but hands out nothing to sign."""
    return os.environ.get("CERES_ORDER_RENTALS", "on") != "view"


def _require_active() -> None:
    from . import land199

    if not land199.active():
        raise HTTPException(status_code=404, detail="Work orders are unavailable")


def _product(symbol: Any, qty: Any) -> tuple[dict[str, Any], int | float]:
    product = next((item for item in catalogue() if item["symbol"] == symbol), None)
    quantity = int(qty) if isinstance(qty, float) and qty.is_integer() else qty
    if product is None or not product["orderable"] or not valid_work_order_quantity(product["symbol"], quantity):
        raise HTTPException(status_code=422, detail="Choose a product and a valid quantity.")
    return product, quantity


def _read_buildings(account: str, symbol: str, quantity: int | float) -> list[dict[str, Any]]:
    return _read_list(account, symbol, quantity)[0]


def _read_list(account: str, symbol: str, quantity: int | float) -> tuple[list[dict[str, Any]], dict[str, int] | None]:
    """The buildings, plus how many the game sent and how many it found."""
    client = LandClient(timeout=8, retries=1)
    try:
        payload = client.building_candidates(account, symbol, quantity).data
        rows = candidate_rows(payload, symbol)
        data = payload["data"] or {}
        total = data.get("total_candidates")
        return rows, {"rows": len(data["buildings"]), "total": total} if type(total) is int else None
    except Exception as exc:
        logger.warning("Work order building list failed: %s", exc)
        raise HTTPException(status_code=502, detail="The game's building list is unavailable.") from exc


def _read_prices() -> dict[str, float]:
    """What one unit of each resource trades for in DEC. Only used to rank the buildings, so a failed read is not an error."""
    try:
        payload = FixedGetTransport(timeout=5, retries=0).get_json(f"{LAND_ORIGIN}/land/liquidity/pools").data
        prices = {row["token_symbol"]: float(row["dec_quantity"]) / float(row["resource_quantity"]) for row in payload["data"]}
        return {symbol: price for symbol, price in prices.items() if 0 < price < float("inf")}
    except Exception as exc:
        logger.warning("Resource prices unavailable for the building order: %s", exc)
        return {}


def _regional(account: str, *, fresh: bool) -> dict[str, Any] | None:
    from .routes_harvest import _balances

    try:
        return _balances(account, fresh=fresh, inflight=True)[0] or None
    except Exception:
        logger.warning("Regional stock unavailable for a work order")
        return None


@router.get("/api/work-orders/catalogue")
def work_order_catalogue():
    _require_active()
    return JSONResponse({"products": list(catalogue())}, headers={"Cache-Control": "no-cache"})


def _stock(regional: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {uid: (row or {}).get("balances") or {} for uid, row in regional.items()}


@router.get("/api/work-orders/stock")
def work_order_stock(request: Request, symbol: str | None = None, player: str | None = None):
    """What each of the player's regions holds, plus the account's own balance of the inputs that no region holds."""
    from .routes_op_preview import _work_order_wallet_balance

    _require_active()
    client_limits.limit(request, "order_market")
    account = player_for_request(request, player)
    regional = _regional(account, fresh=False)
    if regional is None:
        raise HTTPException(status_code=502, detail="Your regional stock is unavailable. Try again.")
    product = next((item for item in catalogue() if item["symbol"] == symbol), None)
    from_account = [item["symbol"] for item in product["inputs"] if item["type"] == "PB"] if product else []
    wallet: dict[str, float | None] = {}
    if from_account:
        try:
            balance = _work_order_wallet_balance(account)
            wallet = {name: balance(name) for name in from_account}
        except Exception:
            logger.warning("work order wallet balances unavailable")
            wallet = dict.fromkeys(from_account)  # unknown, not zero
    return JSONResponse({"stock": _stock(regional), "wallet": wallet}, headers={"Cache-Control": "no-store"})


@router.get("/api/work-orders/buildings")
def work_order_buildings(request: Request, symbol: str, qty: float, player: str | None = None):
    """The buildings the game offers for this order, own and rentable, plus what each region holds."""
    _require_active()
    _found, quantity = _product(symbol, qty)
    client_limits.limit(request, "order_market")
    account = player_for_request(request, player)
    rows, listed = recent(("work-order-buildings", account, symbol, quantity),
                  lambda: _read_list(account, symbol, quantity), CANDIDATE_TTL_SECONDS)
    # For the shortage marks only; the review reads the stock again.
    regional = _regional(account, fresh=False)
    return JSONResponse({
        "listed": listed,
        "buildings": [row for row in rows if row["owner"] == account],
        "rentals": [row for row in rows if row["owner"] not in (None, account) and row["rentable"]
                    and row["rent_int"] is not None and row["unit_costs"] and row["building"] and row["region"]],
        "stock": _stock(regional) if regional else None,
        "prices": recent(("work-order-prices",), _read_prices, PRICE_TTL_SECONDS),
    }, headers={"Cache-Control": "no-store"})


@router.post("/api/work-orders/rental-preview")
def rental_preview(body: dict[str, Any], request: Request, player: str | None = None):
    """Read the building again and build the exact order. Terms worse than reviewed return a reason and no operation."""
    from .routes_op_preview import _work_order_wallet_balance

    _require_active()
    product, quantity = _product(body.get("symbol"), body.get("qty"))
    client_limits.limit(request, "preview")
    account = player_for_request(request, player)
    symbol, source, destination = product["symbol"], body.get("source_region_uid"), body.get("dest_region_uid")
    if product["group"] != "refined":
        destination = None  # items and blueprints go to the account, not to a region
    elif not isinstance(destination, str) or not destination:
        raise HTTPException(status_code=422, detail="Choose where the products go.")
    regional = _regional(account, fresh=True)
    if regional is None:
        raise HTTPException(status_code=502, detail="Your regional stock is unavailable. Try again.")
    if not isinstance(source, str) or source not in regional or (destination is not None and destination not in regional):
        raise HTTPException(status_code=422, detail="Choose one of your own regions.")
    try:
        terms = rental_terms(_read_buildings(account, symbol, quantity), account=account, plot_id=body.get("plot_id"),
                             quantity=quantity, max_rent_int=body.get("max_rent_int"), max_end_date=body.get("max_end_date"))
        preview = build_rented_order_preview(account, terms, symbol=symbol, qty=quantity,
                                             source_region_uid=source, dest_region_uid=destination)
    except RentalChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LandOpError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    costs = preview.pop("order_cost")
    wallet = lambda _symbol: None
    if any(cost["type"] == "PB" for cost in costs):
        try:
            wallet = _work_order_wallet_balance(account)
        except Exception:
            logger.warning("work order wallet balances unavailable")
    preview["order_funding"] = material_funding(costs, wallet, (regional[source] or {}).get("balances"))
    preview["order_ready"] = all(item["shortfall"] == 0 for item in preview["order_funding"])
    preview["signing_enabled"] = rental_signing_enabled()
    if not preview["order_ready"] or not preview["signing_enabled"]:
        preview.update(chunks=[], operations=[], operation_count=0, chunk_count=0)
    return JSONResponse(preview, headers={"Cache-Control": "no-store"})
