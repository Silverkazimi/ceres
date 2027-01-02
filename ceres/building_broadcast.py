"""Server-built previews for Land 1.99 buildings and work orders."""

from __future__ import annotations

import json
import math
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fides.op import Op, required_account, required_key_tier, requests_for_broadcast
from fides_land.ops import LandOpError, building_construction_op, claim_work_orders_op, is_blueprint_symbol, place_work_order_op, set_building_props_op
from fides_land.render import allowlist_rules, evaluate_allowlist

from .notices import notice_catalog
from .transaction_identity import app_identity
from .land199_buildings import STATIC_BY_NAME, building_construction, building_identity, building_projection, food_discount
from .worksite_swap import clearing_pp_required

STATIC = json.loads((Path(__file__).with_name("land199_buildings_static.json")).read_text())
BY_SHORT = {row["shorthand"]: row for row in STATIC}
BY_NAME = {row["name"]: row for row in STATIC}


def building_dec_funding(staking: dict, available: float, costs: list[dict]) -> dict:
    """The game funds a building's one-time plot stake and PB costs from liquid DEC."""
    staked = staking.get("building_dec_staked")
    discount = staking.get("dec_stake_needed_discount")
    if (type(staked) not in (int, float) or not math.isfinite(staked) or staked < 0
            or type(discount) not in (int, float) or not math.isfinite(discount) or not -1 <= discount <= 0):
        raise ValueError("Live building stake figures unavailable")
    minimum = (50_000 * (1 + Decimal(str(discount)))).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    minimum = int(minimum.to_integral_value(rounding=ROUND_CEILING))
    top_up = minimum if staked == 0 else 0
    spent = sum(Decimal(str(item["qty"])) for item in costs if item["symbol"] == "DEC" and item["type"] == "PB")
    shortfall = max(Decimal(0), top_up + spent - Decimal(str(available)))
    return {"minimum": minimum, "staked": staked, "top_up": top_up, "construction_dec": float(spent),
            "available": available, "shortfall": float(shortfall), "ready": shortfall == 0}


def material_funding(costs, wallet_balance, regional: dict | None) -> list[dict]:
    required: dict[tuple[str, str], Decimal] = {}
    for item in costs:
        key = item["type"], item["symbol"]
        required[key] = required.get(key, Decimal(0)) + Decimal(str(item["qty"]))
    funding = []
    for (source, symbol), needed in required.items():
        available = wallet_balance(symbol) if source == "PB" else (regional or {}).get(symbol)
        shortfall = None if available is None else float(max(Decimal(0), needed - Decimal(str(available))))
        funding.append({"symbol": symbol, "source": "wallet" if source == "PB" else "region",
                        "required": float(needed), "available": available, "shortfall": shortfall})
    return funding


def building_material_funding(preview: dict, wallet_balance, regional: dict | None) -> list[dict]:
    # The construction charge is already part of DEC funding.
    costs = [item for item in preview["construction_cost"] if (item["type"], item["symbol"]) != ("PB", "DEC")]
    for symbol, count in (("BIB", preview["box_cost"]), ("TC", preview["construction_time_crystals"])):
        if count:
            costs.append({"type": "PB", "symbol": symbol, "qty": count})
    return material_funding(costs, wallet_balance, regional)


def _preview(op: Op, account: str, app: str, **fields: Any) -> dict[str, Any]:
    key_tier = "Active" if fields.get("kind") == "work_order_place" else "Posting"
    if required_key_tier([op]) != key_tier or required_account([op]) != account:
        raise LandOpError("preview produced an unexpected signing authority")
    operations = requests_for_broadcast([op])
    check = evaluate_allowlist({
        "header": {"allowlist": allowlist_rules(account, app=app), "account": account},
        "waves": [{"chunks": [{"keychain_operations": operations}]}],
    })
    if not check["ok"]:
        raise LandOpError("allowlist refused: " + "; ".join(check["violations"]))
    chunk = {"index": 0, "operations": operations, "op_count": 1,
             "serialized_bytes": len(json.dumps(operations, separators=(",", ":")).encode())}
    return {"account": account, "key_tier": key_tier, "operation_count": 1, "chunk_count": 1,
            "chunks": [chunk], "operations": operations, "hazards": [], "notices": [],
            "notice_catalog": notice_catalog(), **fields}


def build_building_preview(report: dict[str, Any], deed_uid: str, *, account: str,
                           bldg_type: str, target_level: int, time_crystals: int = 0,
                           specialization: str | None = None, bib: int | None = None,
                           app: str | None = None, cost_only: bool = False) -> dict[str, Any]:
    app = app_identity() if app is None else app
    if app != app_identity():
        raise LandOpError(f"Ceres building operations must use app {app_identity()!r}")
    plot = next((p for p in report.get("plots", []) if str(p.get("deed_uid")) == deed_uid), None)
    if plot is None:
        raise ValueError(f"unknown deed_uid {deed_uid!r}")
    facts = plot.get("facts") or {}
    if str(facts.get("status") or "").lower() == "kingdom":
        raise LandOpError("buildings cannot be constructed on a Keep or Castle plot")
    if building_construction(facts) is not None:
        raise LandOpError("A building is already under construction on this plot.")
    building = BY_SHORT.get(bldg_type)
    if building is None:
        raise LandOpError(f"unknown building shorthand {bldg_type!r}")
    current_name, projected_level = building_identity(facts)
    current = BY_NAME.get(str(current_name))
    current_level = projected_level or 0
    try:
        current_level = int(current_level or 0)
    except (TypeError, ValueError):
        current_level = 0
    expected_level = current_level + 1 if current else 1
    if current and current["shorthand"] != bldg_type:
        raise LandOpError("an existing building can only be upgraded as that building")
    if target_level != expected_level:
        raise LandOpError(f"target_level must be current level + 1 ({expected_level})")
    existing_specialties = facts.get("building_specializations")
    if current and specialization and isinstance(existing_specialties, list) and specialization in existing_specialties:
        raise LandOpError("This building already specializes in that resource. Choose another resource.")
    if not isinstance(facts.get("region"), str) or not facts.get("region"):
        raise LandOpError("plot region is unavailable")
    level = next(row for row in building["levels"] if row["level"] == target_level)
    requested_tc = bool(time_crystals)
    construction_pp = Decimal(str(level["construction_pp_required"]))
    if not bib:
        first_clear = (plot.get("staking_facts") or {}).get("has_completed_first_project") is False or any(
            d.get("type") == "no_worksite" for d in plot.get("diagnostics", [])
        )
        if first_clear:
            clearing_pp = clearing_pp_required(facts.get("rarity"), facts.get("status"))
            if clearing_pp is None:
                raise LandOpError("plot clearing PP is unavailable")
            construction_pp += Decimal(str(clearing_pp))
    # The official client uses 10,000 PP per crystal and 0.0025 elemental food
    # per construction PP. Instant builds use no construction food.
    time_crystals = math.ceil(construction_pp / 10_000) if requested_tc else 0
    # Building in Box and fully funded instant builds do not need timed PP.
    if not cost_only and not time_crystals and not bib:
        staking = plot.get("staking_facts") or {}
        if staking.get("worker_count") is not None and float(staking["worker_count"]) <= 0:
            raise LandOpError("This plot has no workers staked, so the game will refuse the build. Stake workers first.")
        if staking.get("total_construction_pp") is not None and float(staking["total_construction_pp"]) <= 0:
            raise LandOpError("This plot has no production power, so the game will refuse the build. Stake productive workers first.")
    biome = str(facts.get("biome") or facts.get("terrain") or "Default")
    costs = next((row for row in level["cost_per_biome"] if row["biome"].lower() == biome.lower()),
                 next(row for row in level["cost_per_biome"] if row["biome"] == "Default"))
    construction_cost = [] if bib else list(costs["construction_cost"])
    if not bib and not time_crystals:
        food = (construction_pp * Decimal("0.0025")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if food:
            construction_cost.append({"symbol": costs["food_symbol"], "qty": float(food), "type": "LR"})
    if cost_only:
        return {"construction_cost": construction_cost, "box_cost": bib, "region_uid": facts["region"],
                "construction_time_crystals": time_crystals}
    # Rebuild with the computed per-level cost; the operation builder accepts exact amounts.
    op = building_construction_op(deed_uid, facts["region"], bldg_type, target_level,
        account=account, time_crystals=time_crystals, specialization=specialization, bib=bib, app=app)
    return _preview(op, account, app, kind="building_construction", deed_uid=deed_uid,
                    bldg_type=bldg_type, target_level=target_level, time_crystals=time_crystals,
                    region_uid=facts["region"], construction_time_crystals=time_crystals,
                    biome=costs["biome"], construction_cost=construction_cost, box_cost=bib)



def _work_order_costs(name, level, facts, staking, body):
    discount = Decimal(str(food_discount(staking)))
    try:
        building = building_projection(name, level, facts.get("terrain"), [])
        recipe = building["order_recipes"][body["symbol"]]
    except (ValueError, KeyError) as exc:
        raise LandOpError("The live recipe cost is unavailable for this building.") from exc
    qty = Decimal(str(body["qty"]))
    cost = [{**item, "qty": str(Decimal(str(item["qty"])) * qty)} for item in recipe["inputs"]]
    # Live blueprint orders charge the recipe's full food amount even on plots with Rationing.
    food_factor = Decimal(1) if is_blueprint_symbol(body["symbol"]) else max(Decimal(0), Decimal(1) + discount)
    food = Decimal(str(recipe["food_required"])) * qty * food_factor
    if food:
        cost.append({"type": "LR", "symbol": recipe["food_symbol"], "qty": str(food)})
    crystals = body.get("time_crystals", 0)
    if crystals:
        cost.append({"type": "PB", "symbol": "TC", "qty": crystals})
    return cost


def build_work_order_preview(report: dict[str, Any], deed_uid: str, *, account: str,
                             action: str, body: dict[str, Any], app: str | None = None) -> dict[str, Any]:
    app = app_identity() if app is None else app
    if app != app_identity():
        raise LandOpError(f"Ceres work orders must use app {app_identity()!r}")
    plot = next((p for p in report.get("plots", []) if str(p.get("deed_uid")) == deed_uid), None)
    if plot is None:
        raise ValueError(f"unknown deed_uid {deed_uid!r}")
    facts = plot.get("facts") or {}
    if action == "place":
        name, level = building_identity(facts)
        if facts.get("is_construction") is True or not name or not level:
            raise LandOpError("work orders require a completed building on this plot")
        if not facts.get("plot_id"):
            raise LandOpError("plot id is unavailable")
        if STATIC_BY_NAME.get(name, {}).get("can_specialize"):
            specializations = facts.get("building_specializations")
            if not isinstance(specializations, list):
                raise LandOpError("Building specialties are unavailable. Refresh the plot before signing.")
            if body.get("symbol") not in specializations:
                raise LandOpError("This building does not specialize in the selected resource.")
        op = place_work_order_op(account=account, app=app, plot_id=facts["plot_id"],
            symbol=body.get("symbol"), qty=body.get("qty"), time_crystals=body.get("time_crystals", 0),
            source_region_uid=body.get("source_region_uid"), dest_region_uid=body.get("dest_region_uid"),
            max_rent_int=body.get("max_rent_int"), max_end_date=body.get("max_end_date"))
        return _preview(op, account, app, kind="work_order_place", deed_uid=deed_uid,
                        work_order_app=app,
                        source_region_uid=body.get("source_region_uid") or facts.get("region"),
                        order_cost=_work_order_costs(name, level, facts, plot.get("staking_facts") or {}, body))
    elif action == "claim":
        if facts.get("is_construction") is True or not all(building_identity(facts)):
            raise LandOpError("completed work orders require a completed building on this plot")
        op = claim_work_orders_op(account=account, app=app, bldg_mode=body.get("bldg_mode", "building"))
    else:
        raise ValueError("action must be place or claim")
    return _preview(op, account, app, kind=f"work_order_{action}", deed_uid=deed_uid)


def build_rented_order_preview(account: str, terms: dict[str, Any], *, symbol: str, qty: int | float,
                               source_region_uid: str, dest_region_uid: str | None) -> dict[str, Any]:
    """An order in another player's building. The fee and finish the player reviewed always go along as limits."""
    app = app_identity()
    row = terms["row"]
    op = place_work_order_op(account=account, app=app, plot_id=row["plot_id"], symbol=symbol, qty=qty,
        source_region_uid=source_region_uid, dest_region_uid=dest_region_uid,
        max_rent_int=terms["max_rent_int"], max_end_date=terms["max_end_date"])
    cost = [{**item, "qty": str(Decimal(str(item["qty"])) * Decimal(str(qty)))} for item in row["unit_costs"] if item["qty"]]
    return _preview(op, account, app, kind="work_order_place", work_order_app=app, order_cost=cost, building=row,
                    source_region_uid=source_region_uid, max_rent_int=terms["max_rent_int"], max_end_date=terms["max_end_date"])


def _joined(account: str, parts: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    """Several reviewed operations as one transaction. Each part has passed the allowlist on its own."""
    operations = [operation for part in parts for operation in part["operations"]]
    chunk = {"index": 0, "operations": operations, "op_count": len(operations),
             "serialized_bytes": len(json.dumps(operations, separators=(",", ":")).encode())}
    return {**parts[0], "operation_count": len(operations), "chunks": [chunk], "operations": operations, **fields}


def build_order_batch_preview(account: str, orders: list[dict[str, Any]]) -> dict[str, Any]:
    """Orders for different buildings in one approval. Every order carries the reviewed latest finish, and a rented one its fee."""
    app = app_identity()
    parts, costs = [], []
    for order in orders:
        terms, qty = order["terms"], order["qty"]
        op = place_work_order_op(account=account, app=app, plot_id=terms["row"]["plot_id"], symbol=order["symbol"], qty=qty,
            source_region_uid=order["source"], dest_region_uid=order["dest"],
            max_rent_int=terms["max_rent_int"], max_end_date=terms["max_end_date"])
        parts.append(_preview(op, account, app, kind="work_order_place", work_order_app=app))
        costs.append([{**item, "qty": str(Decimal(str(item["qty"])) * Decimal(str(qty)))} for item in terms["row"]["unit_costs"] if item["qty"]])
    return _joined(account, parts, order_costs=costs)


def build_bulk_rent_settings_preview(account: str, groups: list[tuple[list[int], dict[str, Any]]]) -> dict[str, Any]:
    app = app_identity()
    return _joined(account, [_preview(set_building_props_op(account=account, app=app, plot_id=plots, changes=changes), account, app, kind="rent_settings")
                             for plots, changes in groups])


def build_rent_settings_preview(account: str, plot_id: int, changes: dict[str, Any]) -> dict[str, Any]:
    app = app_identity()
    return _preview(set_building_props_op(account=account, app=app, plot_id=plot_id, changes=changes), account, app, kind="rent_settings")


def build_claim_all_preview(account: str) -> dict[str, Any]:
    app = app_identity()
    op = claim_work_orders_op(account=account, app=app, bldg_mode="building")
    return _preview(op, account, app, kind="work_order_claim")
