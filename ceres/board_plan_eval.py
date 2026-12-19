"""IN-0267 phase 1: planned values for a virtual board plan, computed on the board's own capture.

A board plan is a virtual clean sheet: a changed plot holds exactly its planned assets (workers, Runi,
Power Core, Totem, Title) and nothing else. This module prices that target roster with the one shared
roster evaluator (`candidates.stage_impact` and its `_project_staged_plot_state`) by expressing the target
as "remove every live asset of the plot, then stake the planned ones". It never reads the network, the
chain or the game API: input is the already-loaded capture, output is plain numbers or an explicit
`unknown` with a reason. A plot whose live assets are not fully known (quick capture, failed detail read,
worker count larger than the known roster) is `unknown`, never priced from partial data.

Per planned asset it also returns the asset's real state from the same capture: where it is staked now,
and the server's cooldown vocabulary with the Survival gate (`cooldown_state(..., survival_date=...)`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import replace
from typing import Any

from .board import _rarity_name, load_details_by_id
from .bcx_cap import resolve_bcx_max
from .candidates import (
    _plots_cached,
    _project_staged_plot_state,
    _projected_grain_food,
    _stage_asset_record,
    cooldown_state,
    stage_impact,
)
from .capacity import _structure_identity, potential_worker_capacity, structure_capacity_index
from .harvest import hourly_resource_costs
from .land199_buildings import BUILDINGS, building_projection
from .metrics import land_ability_row
from .worksite_swap import WORKSITE_NAME, deed_status_token_boost_for, legal_targets
from .op_preview import GROUP_STAKE_TYPES, AssetIndex, _asset_record
from praetoria.land_reallocate import _scoring_allocation

MAX_ROWS = 50
MAX_PLACEMENTS_PER_ROW = 60
GROUPS = tuple(GROUP_STAKE_TYPES)
_GROUP_BY_STAKE_TYPE = {stake_type: group for group, stake_type in GROUP_STAKE_TYPES.items()}
_INCOMPLETE_FETCH = {"not_requested", "failed", "dropped_stale"}


def live_placements_from_capture(report: dict[str, Any]) -> list[dict[str, Any]]:
    """An exact named-setup seed from the existing capture, with no live reads.

    Refuse a partial capture instead of silently creating an empty slot where an
    occupant is known to exist. The browser's lean board intentionally omits
    worker identities, so this uses the capture's worker and bonus asset rows.
    """
    plots = {str(plot.get("deed_uid")): plot for plot in report.get("plots", [])}
    if not plots:
        raise ValueError("The board capture has no plots.")
    placements: list[dict[str, Any]] = []
    known_workers: dict[str, int] = {deed: 0 for deed in plots}
    known_bonus: dict[str, set[str]] = {deed: set() for deed in plots}
    seen_assets: set[str] = set()
    seen_slots: set[tuple[str, str, int]] = set()
    for group, rows in (("worker", report.get("workers", [])), ("item", report.get("bonus_assets", []))):
        if not isinstance(rows, list):
            raise ValueError("The captured asset roster is incomplete.")
        for asset in rows:
            deed = str(asset.get("stake_ref_uid") or "")
            if deed not in plots:
                continue
            stake_type = str(asset.get("stake_type_uid") or "")
            if group == "worker":
                if stake_type not in {GROUP_STAKE_TYPES["worker"], GROUP_STAKE_TYPES["runi"]}:
                    raise ValueError("A live card has an unknown slot type.")
                kind = "runi" if stake_type == GROUP_STAKE_TYPES["runi"] else "worker"
                slot = 0 if kind == "runi" else asset.get("slot")
                if kind == "worker" and (isinstance(slot, bool) or not isinstance(slot, int) or slot < 1):
                    raise ValueError("A live worker has no known slot.")
                slot_index = 0 if kind == "runi" else slot - 1
                known_workers[deed] += 1
            else:
                kind = _GROUP_BY_STAKE_TYPE.get(stake_type)
                if kind not in {"power_core", "totem", "title"}:
                    raise ValueError("A live item has an unknown slot type.")
                slot_index = 0
                known_bonus[deed].add(kind)
            ref = asset.get("asset_ref") or asset.get("uid")
            if not ref or not asset.get("name"):
                raise ValueError("A live occupant has no known identity or name.")
            key = (deed, kind, slot_index)
            if str(ref) in seen_assets or key in seen_slots:
                raise ValueError("The live capture has duplicate assets or slots.")
            seen_assets.add(str(ref)); seen_slots.add(key)
            placements.append({"deed_uid": deed, "group_id": kind, "slot_index": slot_index,
                               "asset_ref": str(ref), "name": str(asset["name"]),
                               "asset": {field: asset[field] for field in ("asset_ref", "name", "card_detail_id", "edition", "foil", "level", "bcx", "boost", "item_detail_id")
                                         if asset.get(field) is not None}})
    for deed, plot in plots.items():
        facts = plot.get("staking_facts") or {}
        count = facts.get("worker_count")
        if isinstance(count, (int, float)) and count > known_workers[deed]:
            raise ValueError("Some live workers were not loaded in the board capture.")
        bonus = known_bonus[deed]
        if (facts.get("totem_boost") or 0) > 0 and "totem" not in bonus:
            raise ValueError("A live Totem has no known identity in the board capture.")
        if (facts.get("title_boost") or 0) > 0 and "title" not in bonus:
            raise ValueError("A live Title has no known identity in the board capture.")
        if facts.get("is_power_core_staked") and "power_core" not in bonus:
            raise ValueError("A live Power Core has no known identity in the board capture.")
    return placements


def _num(value: Any, default: float | None = 0.0) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _unknown(deed_uid: str, reason: str) -> dict[str, Any]:
    return {"deed_uid": deed_uid, "coverage": "unknown", "reason": reason}


def _target_missing_facts(plot_row: dict[str, Any], placements: list[dict[str, Any]],
                          report: dict[str, Any], details_by_id: dict[int, dict[str, Any]]) -> str | None:
    """Check facts actually needed by a target; live occupant identities are irrelevant."""
    facts = plot_row.get("staking_facts") or {}
    for field in ("max_workers_allowed", "total_base_pp_cap", "deed_rarity_boost", "totem_boost", "title_boost", "runi_boost"):
        if facts.get(field) is None:
            return f"missing_plot_{field}"
    for placement in placements:
        asset = _stage_asset_record(report, str(placement["asset_ref"]))
        if asset is None:
            return "asset_unknown"
        if placement["group_id"] in {"worker", "runi"}:
            if asset.get("land_base_pp") is None:
                return "missing_asset_land_base_pp"
            detail_id = asset.get("card_detail_id")
            detail = details_by_id.get(detail_id) if detail_id is not None else None
            if detail is None or not isinstance(detail.get("stats"), dict) or asset.get("level") is None:
                return "missing_card_ability_data"
            table = detail["stats"].get("land_abilities")
            if isinstance(table, list) and table and (not isinstance(asset["level"], int) or asset["level"] > len(table)):
                return "missing_card_level_ability_data"
            if placement["group_id"] == "worker" and not (detail.get("color") or asset.get("color")):
                return "missing_card_color"
        if placement["group_id"] in {"totem", "title"} and asset.get("boost") is None and asset.get(f"{placement['group_id']}_boost") is None:
            return "missing_item_boost"
    return None


def _live_removals(report: dict[str, Any], deed_uid: str, plot, plot_row: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Unstake moves for every live asset of the plot, or None when the live roster is not fully known."""
    moves: list[dict[str, Any]] = []
    for card in plot.cards:
        moves.append({"deed_uid": deed_uid, "group_id": "worker", "action": "unstake", "asset_ref": card.get("asset_ref"),
                      "slot_index": (int(card["slot"]) - 1) if isinstance(card.get("slot"), int) and card["slot"] > 0 else None})
    runis = [worker for worker in report.get("workers", [])
             if str(worker.get("stake_ref_uid")) == deed_uid and worker.get("stake_type_uid") == "STK-LND-RUNI"]
    moves.extend({"deed_uid": deed_uid, "group_id": "runi", "action": "unstake", "asset_ref": runi.get("asset_ref"), "slot_index": 0}
                 for runi in runis)
    for item in report.get("bonus_assets", []):
        if str(item.get("stake_ref_uid")) != deed_uid:
            continue
        group = _GROUP_BY_STAKE_TYPE.get(str(item.get("stake_type_uid") or ""))
        if group is None:
            return None
        moves.append({"deed_uid": deed_uid, "group_id": group, "action": "unstake", "asset_ref": item.get("asset_ref"), "slot_index": 0})
    if any(not move.get("asset_ref") for move in moves):
        return None
    known_workers = len(plot.cards) + len(runis)
    live_count = _num((plot_row.get("staking_facts") or {}).get("worker_count"), None)
    if live_count is not None and live_count > known_workers:
        return None
    return moves


def asset_state(report: dict[str, Any], asset_ref: str, group_id: str, *, index: AssetIndex, now: datetime) -> dict[str, Any]:
    """The asset's real state from the capture: location and the server's cooldown verdict (Survival included)."""
    record = _asset_record(report, asset_ref, group_id, index) if group_id in GROUP_STAKE_TYPES else None
    if record is None:
        return {"asset_ref": asset_ref, "known": False}
    facts = record.get("facts") or {}
    bucket = record.get("bucket") or ("staked" if record.get("staked") else "unstaked_apparent")
    stake_type = str(record.get("stake_type_uid") or GROUP_STAKE_TYPES[group_id])
    cooldown = cooldown_state(bucket, facts.get("stake_end_date"), stake_type, now, survival_date=facts.get("survival_date"))
    return {
        "asset_ref": asset_ref, "known": True, "staked": bool(record.get("staked")),
        "location_deed_uid": record.get("deed_uid") if record.get("staked") else None,
        "location_slot": record.get("slot") if record.get("staked") else None,
        "cooldown": cooldown,
    }


def evaluate_target_row(report: dict[str, Any], deed_uid: str, placements: list[dict[str, Any]], *,
                        details_by_id: dict[int, dict[str, Any]], plots: dict[str, Any], structure: dict[str, Any] | None = None) -> dict[str, Any]:
    plot = plots.get(deed_uid)
    plot_row = next((row for row in report.get("plots", []) if str(row.get("deed_uid")) == deed_uid), None)
    if plot is None or plot_row is None:
        return _unknown(deed_uid, "plot_gone")
    facts = plot_row.get("staking_facts") or {}
    missing = _target_missing_facts(plot_row, placements, report, details_by_id)
    if missing:
        return _unknown(deed_uid, missing)
    stakes = []
    for placement in placements:
        stakes.append({"deed_uid": deed_uid, "group_id": placement["group_id"], "action": "stake",
                       "asset_ref": str(placement["asset_ref"]), "slot_index": placement["slot_index"]})
    moves = stakes
    target_report = report
    target_plots = plots
    if structure:
        kind, target = structure.get("kind"), structure.get("target")
        if kind == "worksite":
            legal = legal_targets((plot_row.get("facts") or {}).get("terrain"), (plot_row.get("facts") or {}).get("resource"),
                                  (plot_row.get("facts") or {}).get("status"), (plot_row.get("facts") or {}).get("magic_type"))
            if target not in (legal or []):
                return _unknown(deed_uid, "invalid_worksite_target")
            old_bonus = _num(facts.get("deed_status_token_boost")) or 0
            new_bonus = deed_status_token_boost_for(target, (plot_row.get("facts") or {}).get("status"))
            target_plots = {**plots, deed_uid: replace(plot, resource=target.upper(), mult=plot.mult - old_bonus + new_bonus)}
            target_row = {**plot_row, "facts": {**(plot_row.get("facts") or {}), "resource": target.upper(), "worksite_type": WORKSITE_NAME[target]},
                          "staking_facts": {**facts, "deed_status_token_boost": new_bonus},
                          "worksite_facts": {**(plot_row.get("worksite_facts") or {}), "project_type": f"worksite_{target}",
                                             "resource_recipe": None}}
            target_report = {**report, "plots": [target_row if str(row.get("deed_uid")) == deed_uid else row for row in report.get("plots", [])]}
            plot_row = target_row
            plot = target_plots[deed_uid]
        elif kind == "building":
            if target not in BUILDINGS or structure.get("level") not in range(1, 6):
                return _unknown(deed_uid, "invalid_building_target")
            try:
                empty_building = building_projection(target, structure["level"], (plot_row.get("facts") or {}).get("terrain"), [])
            except (ValueError, KeyError, TypeError):
                return _unknown(deed_uid, "building_facts_missing")
            target_row = {**plot_row,
                          "facts": {**(plot_row.get("facts") or {}), "building_type": target,
                                    "building_level": structure["level"], "worksite_type": target},
                          "worksite_facts": {**(plot_row.get("worksite_facts") or {}), "project_type": f"building_{target.lower().replace(' ', '_')}",
                                             "resource_recipe": None},
                          "staking_facts": {**facts, "max_workers_allowed": empty_building["slots_total"]}}
            target_report = {**report, "plots": [target_row if str(row.get("deed_uid")) == deed_uid else row for row in report.get("plots", [])]}
            plot_row = target_row
        else:
            return _unknown(deed_uid, "invalid_structure")
    try:
        if moves:
            impact = stage_impact(target_report, deed_uid, moves, details_by_id=details_by_id, plots=target_plots, target_roster=True)
        else:
            impact = None
        state = _project_staged_plot_state(target_report, deed_uid, moves, details_by_id, plot, plot_row, target_roster=True)
    except (KeyError, ValueError, LookupError):
        return _unknown(deed_uid, "not_priceable")
    powered_slots = state["worker_capacity"]
    cards = list(state["after_cards"])
    if powered_slots > 0:
        cards = [card for card in cards if (int(card.get("slot") or 0)) <= powered_slots]
    allocation = _scoring_allocation(cards, plot.base_cap)
    if allocation is None:
        return _unknown(deed_uid, "not_priceable")
    runi_base = sum(_num(runi.get("land_base_pp")) or 0.0 for runi in state["after_runis"])
    base_pp = sum(_num(card.get("base")) or 0.0 for card in cards) + runi_base
    base_after_cap = sum(float(value) for value in allocation.values()) + runi_base
    construction = sum(float(allocation[str(card["asset_ref"])]) * (1 + plot.terrain(card.get("color") or "Gray", card.get("secondary_color")))
                       for card in cards) + runi_base
    harvest = _num(impact.get("resulting_harvest")) if impact else 0.0
    work = impact.get("resulting_work_per_hour") if impact else 0.0
    if not state["after_powered"]:
        harvest, work = 0.0, (0.0 if work is not None else None)
    runi_staked = bool(state["after_runis"])
    regular = len(state["after_cards"])
    _identity, family = _structure_identity(plot_row)
    capacity_index = structure_capacity_index(report)
    card_capacity = potential_worker_capacity(plot_row, capacity_index) if family == "worksite" else int(powered_slots)
    food = _projected_grain_food(cards, state["after_runis"], allocation, details_by_id)
    if not state["after_powered"]:
        food = 0.0
    materials = hourly_resource_costs(plot_row.get("worksite_facts"), {**(plot_row.get("staking_facts") or {}),
                                                                      "total_base_pp_after_cap": base_after_cap}, plot_row.get("facts"))
    cap = _num((plot_row.get("staking_facts") or {}).get("total_base_pp_cap"), None)
    result = {
        "deed_uid": deed_uid, "coverage": "complete",
        "harvest_pp": harvest, "construction_pp": construction, "base_pp": base_pp, "base_pp_after_cap": base_after_cap,
        "base_pp_cap": cap, "base_pp_cap_reached": bool(cap is not None and base_pp - runi_base >= cap),
        "work_per_hour": work, "multiplier": state["after_mult"], "powered": bool(state["after_powered"]),
        "grain_cost_per_hour": food,
        "wood_cost_per_hour": (materials or {}).get("WOOD"), "stone_cost_per_hour": (materials or {}).get("STONE"),
        "iron_cost_per_hour": (materials or {}).get("IRON"),
        "capacity": {"worker_count": regular + (1 if runi_staked else 0), "runi_staked": runi_staked, "card_capacity": card_capacity,
                     "display": f"{regular}/{card_capacity}+R" if runi_staked else f"{regular}/{card_capacity}"},
    }
    holders = []
    for card in cards:
        ability_row = land_ability_row(card.get("card_detail_id"), card.get("level"), details_by_id)
        if ability_row is not None:
            holders.append({"asset_ref": card.get("asset_ref"), "name": card.get("name"), "card_detail_id": card.get("card_detail_id"),
                            "level": card.get("level"), "land_abilities": ability_row,
                            "codes": [entry[0] if isinstance(entry, list) else entry for entry in ability_row],
                            "sole_holder_for": [], "sub_type": (details_by_id.get(card.get("card_detail_id")) or {}).get("sub_type")})
    result["ability_holders"] = holders
    result["food_discount_cards"] = [{"name": holder["name"], "code": entry[0], "rate": entry[1]}
        for holder in holders for entry in holder["land_abilities"]
        if isinstance(entry, list) and len(entry) > 1 and entry[0] in {"RATIONING", "RATIONING_LITE"}
        and (entry[0] != "RATIONING_LITE" or base_after_cap <= 20_000)]
    result["food_discount"] = sum(min([float(entry[1]) for holder in holders for entry in holder["land_abilities"]
        if isinstance(entry, list) and len(entry) > 1 and entry[0] == code] or [0])
        for code in (("RATIONING", "RATIONING_LITE") if base_after_cap <= 20_000 else ("RATIONING",)))
    result["dec_discount_cards"] = [holder["name"] for holder in holders for entry in holder["land_abilities"]
        if isinstance(entry, list) and entry and entry[0] == "DD"]
    if structure and structure["kind"] == "building":
        workers = []
        for card in cards:
            raw = _stage_asset_record(report, str(card["asset_ref"])) or {}
            abilities = land_ability_row(card.get("card_detail_id"), card.get("level"), details_by_id)
            workers.append({"name": card.get("name"), "card_detail_id": card.get("card_detail_id"), "slot": card.get("slot"),
                            "base_pp": card.get("base"), "base_pp_after_cap": allocation.get(str(card["asset_ref"])),
                            "construction_pp": float(allocation.get(str(card["asset_ref"]), 0)) * (1 + plot.terrain(card.get("color") or "Gray", card.get("secondary_color"))),
                            "is_ability_holder": abilities is not None, "bcx": raw.get("bcx"),
                            "bcx_max": raw.get("bcx_max") or resolve_bcx_max(card.get("card_detail_id"), raw.get("edition"),
                                _rarity_name((details_by_id.get(card.get("card_detail_id")) or {}).get("rarity")), raw.get("gold"), raw.get("card_set"), raw.get("foil")),
                            "foil": raw.get("foil")})
        if any(worker["is_ability_holder"] and (worker["bcx"] is None or worker["bcx_max"] is None)
               for worker in workers):
            return _unknown(deed_uid, "missing_building_foreman_bcx")
        discounts = [entry for card in cards for entry in (land_ability_row(card.get("card_detail_id"), card.get("level"), details_by_id) or [])
                     if isinstance(entry, list) and len(entry) > 1 and entry[0] in {"DD", "RATIONING", "RATIONING_LITE"}]
        dec_discount = max([max(0, -float(e[1])) for e in discounts if e[0] == "DD"] or [0])
        food_discount = sum(min([float(e[1]) for e in discounts if e[0] == code] or [0])
            for code in (("RATIONING", "RATIONING_LITE") if base_after_cap <= 20_000 else ("RATIONING",)))
        try:
            building = building_projection(structure["target"], structure["level"], (plot_row.get("facts") or {}).get("terrain"), workers,
                production_boost=state["after_mult"] - 1, rarity_boost=_num(facts.get("deed_rarity_boost")) or 0,
                status_boost=_num(facts.get("deed_status_token_boost")) or 0, dec_discount=dec_discount,
                plot_totals={"total_base_pp": base_pp, "total_base_pp_after_cap": base_after_cap, "total_construction_pp": construction,
                             "worker_count": regular}, food_discount=food_discount)
        except (ValueError, KeyError, TypeError):
            return _unknown(deed_uid, "building_facts_missing")
        if not state["after_powered"]:
            building["pp_per_hour"] = 0.0
            building["food_per_hour"] = 0.0
            building["orders"] = [{**order, "hours": None, "units_per_hour": 0.0} for order in building["orders"]]
        building["kind"] = "building"
        building["specialization"] = structure.get("specialization")
        result["structure"] = building
        result["work_per_hour"] = building["pp_per_hour"]
        result["grain_cost_per_hour"] = building["food_per_hour"]
        result["base_pp_cap"] = building["cap"]
        result["base_pp_after_cap"] = building["base_pp_used"]
        result["base_pp_cap_reached"] = bool(building["cap"] and base_pp >= building["cap"])
        result["capacity"]["card_capacity"] = building["slots_total"]
        result["capacity"]["display"] = f"{building['slots_used']}/{building['slots_total']}"
    elif structure:
        result["structure"] = {**structure, "name": WORKSITE_NAME[structure["target"]]}
    return result


def evaluate_targets(report: dict[str, Any], rows: list[dict[str, Any]], *, now: datetime | None = None,
                     details_by_id: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Planned values per requested plot plus the real state of every planned asset. Pure; no I/O beyond the
    card-detail catalogue already used by the evaluator."""
    now = now or datetime.now(timezone.utc)
    details_by_id = details_by_id if details_by_id is not None else load_details_by_id()
    plots = _plots_cached(report, details_by_id)
    index = AssetIndex(report)
    out_rows = []
    assets: dict[str, dict[str, Any]] = {}
    for row in rows:
        deed_uid = str(row["deed_uid"])
        placements = row["placements"]
        for placement in placements:
            ref = str(placement["asset_ref"])
            if ref not in assets:
                assets[ref] = asset_state(report, ref, placement["group_id"], index=index, now=now)
        out_rows.append(evaluate_target_row(report, deed_uid, placements, details_by_id=details_by_id, plots=plots, structure=row.get("structure")))
    return {"generated_at": report.get("generated_at"), "rows": out_rows, "assets": assets}
