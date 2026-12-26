"""Products and buildings for the general "New order" screen.

The catalogue comes from the shipped building tables. The building list comes from the game's own
`/land/buildings/candidate`, which already knows specializations, queues and finish times. Recorded answers:
`tests/ceres/fixtures/work_orders/`.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from functools import lru_cache
from typing import Any

from fides_land.ops import is_blueprint_symbol

from .land199_buildings import FOOD_LABELS, STATIC_BUILDINGS, STONE_LABELS, food_discount

BUILDING_NAMES = {row["shorthand"]: row["name"] for row in STATIC_BUILDINGS}
METAL_BARS = frozenset({"IBAR", "TBAR", "CBAR", "RBAR", "VBAR"})
OTHER_REFINED = frozenset({"PLANK", "AURA", "RESEARCH"})
# The game sells the level 3 Aura Lab blueprint as a permit; no accepted order for it has been seen yet.
PERMIT_SYMBOL = "PERMIT.AL"


def product_group(symbol: str, wire_type: str) -> tuple[str, str | None]:
    """The two filters of a product: (products filter, type filter). An unknown refined resource is an error."""
    if is_blueprint_symbol(symbol) or symbol == PERMIT_SYMBOL:
        return "blueprint", None
    if wire_type != "LR":
        return "item", None
    if symbol in FOOD_LABELS and symbol != "GRAIN":
        return "refined", "food"
    if symbol in STONE_LABELS:
        return "refined", "stone"
    if symbol in METAL_BARS:
        return "refined", "metal"
    if symbol in OTHER_REFINED:
        return "refined", "misc"
    raise ValueError(f"no product group for {symbol!r}")


@lru_cache(maxsize=1)
def catalogue() -> tuple[dict[str, Any], ...]:
    """Every orderable product once: its building, the lowest level that can make it, and the inputs every such building needs.

    Food, and for two products more, depends on the building's terrain. `varying` lists each possible set of those costs."""
    products: dict[str, dict[str, Any]] = {}
    recipes: dict[str, list[dict[str, Any]]] = {}
    for building in STATIC_BUILDINGS:
        for level in building["levels"]:
            for table in level.get("recipes_per_biome") or []:
                for recipe in table["recipes"]:
                    symbol = recipe["output_symbol"]
                    recipes.setdefault(symbol, []).append(recipe)
                    known = products.get(symbol)
                    if known is None:
                        group, kind = product_group(symbol, recipe["type"])
                        products[symbol] = {"symbol": symbol, "building": building["name"], "level": level["level"],
                                            "specialized": bool(building["can_specialize"]), "group": group, "type": kind,
                                            "orderable": symbol != PERMIT_SYMBOL,
                                            "inputs": [{key: item[key] for key in ("type", "symbol", "qty")} for item in recipe["inputs"]]}
                    elif known["building"] != building["name"]:
                        raise ValueError(f"{symbol!r} is made by two building types")
                    else:
                        known["level"] = min(known["level"], level["level"])
                        # Research and Wagon Kits need one element-specific input that depends on the building's terrain.
                        everywhere = {(item["symbol"], item["qty"]) for item in recipe["inputs"]}
                        known["inputs"] = [item for item in known["inputs"] if (item["symbol"], item["qty"]) in everywhere]
    for symbol, product in products.items():
        everywhere = {(item["symbol"], item["qty"]) for item in product["inputs"]}
        varying: list[list[dict[str, Any]]] = []
        for recipe in recipes[symbol]:
            costs = [{"symbol": item["symbol"], "qty": item["qty"]} for item in recipe["inputs"] if (item["symbol"], item["qty"]) not in everywhere]
            costs.append({"symbol": recipe["food_symbol"], "qty": recipe["food_required"]})
            if costs not in varying:
                varying.append(costs)
        product["varying"] = varying
    return tuple(products.values())


def _number(value: Any, low: float = 0, high: float = math.inf) -> float | int | None:
    ok = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    return value if ok else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= 80 else None


def _unit_costs(raw: dict[str, Any], symbol: str) -> list[dict[str, Any]] | None:
    """Inputs for one unit, food included, by the same rules as an order in an own building."""
    recipe = raw["recipe"]
    inputs = recipe.get("inputs")
    food, amount = _text(recipe.get("food_symbol")), _number(recipe.get("food_required"))
    if not isinstance(inputs, list) or food is None or amount is None:
        return None
    costs = []
    for item in inputs:
        if not isinstance(item, dict) or item.get("type") not in ("LR", "PB"):
            return None
        name, quantity = _text(item.get("symbol")), _number(item.get("qty"))
        if name is None or quantity is None:
            return None
        costs.append({"type": item["type"], "symbol": name, "qty": quantity})
    # Blueprint orders are charged the full food amount.
    factor = Decimal(1) if is_blueprint_symbol(symbol) else max(Decimal(0), 1 + Decimal(str(food_discount(raw))))
    costs.append({"type": "LR", "symbol": food, "qty": float(Decimal(str(amount)) * factor)})
    return costs


def rent_permille(value: Any) -> int | None:
    """The fee as the game's `max_rent_int`: a fraction times 1000. A finer fee is rounded up, so it is never understated."""
    fraction = _number(value, 0, 1)
    return None if fraction is None else int((Decimal(str(fraction)) * 1000).to_integral_value(ROUND_CEILING))


def candidate_rows(payload: Any, symbol: str) -> list[dict[str, Any]]:
    """Named fields of the game's building list. `data: null` means no suitable building; a malformed row is dropped."""
    if not isinstance(payload, dict) or payload.get("status") != "success" or "data" not in payload:
        raise ValueError("Invalid building list")
    data = payload["data"]
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("buildings"), list):
        raise ValueError("Invalid building list")
    rows = []
    for raw in data["buildings"]:
        if not isinstance(raw, dict) or type(raw.get("plot_id")) is not int or raw["plot_id"] < 1:
            continue
        recipe = raw.get("recipe")
        if not isinstance(recipe, dict) or recipe.get("output_symbol") != symbol:
            continue
        queued, size = raw.get("queued_orders"), raw.get("max_queue_size")
        rows.append({
            "plot_id": raw["plot_id"], "owner": _text(raw.get("building_owner")),
            "queued": queued if type(queued) is int and queued >= 0 else None,
            "queue_size": size if type(size) is int and size > 0 else None,
            "hours": _number(raw.get("duration_hours")),
            "start": _text(raw.get("expected_start_date")), "finish": _text(raw.get("expected_end_date")),
            "min_items": _number(raw.get("min_items_in_work_order")),
            "max_items": _number(raw.get("max_items_in_work_order")),
            "max_hours": _number(raw.get("max_work_order_hours")),
            "rentable": raw.get("is_rentable") is True, "rent_int": rent_permille(raw.get("rent_percent")),
            "building": BUILDING_NAMES.get(raw.get("building_type")),
            "level": raw["building_level"] if raw.get("building_level") in (1, 2, 3, 4, 5) else None,
            "region": _text(raw.get("region_uid")), "territory": _text(raw.get("territory")), "terrain": _text(raw.get("biome")),
            "plot": _plot_label(raw), "unit_costs": _unit_costs(raw, symbol),
            "food_saved": 0 if is_blueprint_symbol(symbol) else round(min(1.0, max(0.0, -float(food_discount(raw)))) * 100),
        })
    return rows


def _plot_label(raw: dict[str, Any]) -> str | None:
    parts = [raw.get(f"{name}_number") for name in ("region", "tract", "plot")]
    return "-".join(map(str, parts)) if all(type(part) is int for part in parts) else None


FINISH_SLACK = timedelta(minutes=15)  # the game's own page allows the same


class RentalChanged(ValueError):
    """The building cannot take this order on the reviewed terms. The message is shown to the player."""


def _instant(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def rental_terms(rows: list[dict[str, Any]], *, account: str, plot_id: Any, quantity: int | float,
                 max_rent_int: Any = None, max_end_date: Any = None) -> dict[str, Any]:
    """Check one rentable building against the limits of its maintainer and against the terms the player reviewed."""
    row = next((item for item in rows if type(plot_id) is int and item["plot_id"] == plot_id), None)
    if row is None or not row["rentable"] or row["owner"] is None or row["owner"] == account:
        raise RentalChanged("This building is no longer offered for this order. Choose another building.")
    finish = _instant(row["finish"])
    known = (row["rent_int"], row["unit_costs"], row["queued"], row["queue_size"], row["hours"], row["min_items"],
             row["max_items"], row["max_hours"], row["region"], finish)
    if any(value is None for value in known):
        raise RentalChanged("The game did not return complete terms for this building. Choose another building.")
    if row["queued"] >= row["queue_size"]:
        raise RentalChanged("This building's queue is now full. Choose another building.")
    if not row["min_items"] <= quantity <= row["max_items"] or row["hours"] > row["max_hours"]:
        raise RentalChanged("This order is outside the limits set by the building's owner. Choose another building or amount.")
    if max_rent_int is not None and (type(max_rent_int) is not int or row["rent_int"] > max_rent_int):
        raise RentalChanged("The owner raised the rental fee. Review the building again.")
    limit = finish + FINISH_SLACK
    if max_end_date is not None:
        limit = _instant(max_end_date)
        if limit is None or finish > limit:
            raise RentalChanged("The order would now finish later than you reviewed. Review the building again.")
    end = limit.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {"row": row, "max_rent_int": row["rent_int"] if max_rent_int is None else max_rent_int, "max_end_date": end}
