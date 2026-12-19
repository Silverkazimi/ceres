"""Server-built previews for Land 1.99 buildings and work orders."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from fides.op import Op, required_account, required_key_tier, requests_for_broadcast
from fides_land.ops import LandOpError, building_construction_op, claim_work_orders_op, place_work_order_op
from fides_land.render import allowlist_rules, evaluate_allowlist

from .notices import notice_catalog
from .transaction_identity import app_identity
from .land199_buildings import STATIC_BY_NAME, building_identity
from .worksite_swap import clearing_pp_required

STATIC = json.loads((Path(__file__).with_name("land199_buildings_static.json")).read_text())
BY_SHORT = {row["shorthand"]: row for row in STATIC}
BY_NAME = {row["name"]: row for row in STATIC}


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
                           specialization: str | None = None, bib: str | None = None,
                           app: str | None = None) -> dict[str, Any]:
    app = app_identity() if app is None else app
    if app != app_identity():
        raise LandOpError(f"Ceres building operations must use app {app_identity()!r}")
    plot = next((p for p in report.get("plots", []) if str(p.get("deed_uid")) == deed_uid), None)
    if plot is None:
        raise ValueError(f"unknown deed_uid {deed_uid!r}")
    facts = plot.get("facts") or {}
    if str(facts.get("status") or "").lower() == "kingdom":
        raise LandOpError("buildings cannot be constructed on a Keep or Castle plot")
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
    if not isinstance(facts.get("region"), str) or not facts.get("region"):
        raise LandOpError("plot region is unavailable")
    level = next(row for row in building["levels"] if row["level"] == target_level)
    requested_tc = bool(time_crystals)
    if requested_tc:
        # ConfirmBuildOverlay-DHQOgqhS: isWorksite ? deed.time_crystal_value : 10000.
        pp = float(level["construction_pp_required"])
        first_clear = (plot.get("staking_facts") or {}).get("has_completed_first_project") is False or any(
            d.get("type") == "no_worksite" for d in plot.get("diagnostics", [])
        )
        if first_clear:
            clearing_pp = clearing_pp_required(facts.get("rarity"), facts.get("status"))
            if clearing_pp is None:
                raise LandOpError("plot clearing PP is unavailable")
            pp += clearing_pp
        time_crystals = math.ceil(pp / 10000)
    else:
        time_crystals = 0
    # Building in Box and fully funded instant builds do not need timed PP.
    if not time_crystals and not bib:
        staking = plot.get("staking_facts") or {}
        if staking.get("worker_count") is not None and float(staking["worker_count"]) <= 0:
            raise LandOpError("This plot has no workers staked, so the game will refuse the build. Stake workers first.")
        if staking.get("total_construction_pp") is not None and float(staking["total_construction_pp"]) <= 0:
            raise LandOpError("This plot has no production power, so the game will refuse the build. Stake productive workers first.")
    # Rebuild with the computed per-level cost; the operation builder accepts exact amounts.
    op = building_construction_op(deed_uid, facts["region"], bldg_type, target_level,
        account=account, time_crystals=time_crystals, specialization=specialization, bib=bib, app=app)
    biome = str(facts.get("biome") or facts.get("terrain") or "Default")
    costs = next((row for row in level["cost_per_biome"] if row["biome"].lower() == biome.lower()),
                 next(row for row in level["cost_per_biome"] if row["biome"] == "Default"))
    return _preview(op, account, app, kind="building_construction", deed_uid=deed_uid,
                    bldg_type=bldg_type, target_level=target_level, time_crystals=time_crystals,
                    construction_time_crystals=time_crystals,
                    biome=costs["biome"], construction_cost=costs["construction_cost"])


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
    elif action == "claim":
        if facts.get("is_construction") is True or not all(building_identity(facts)):
            raise LandOpError("completed work orders require a completed building on this plot")
        op = claim_work_orders_op(account=account, app=app, bldg_mode=body.get("bldg_mode", "building"))
    else:
        raise ValueError("action must be place or claim")
    return _preview(op, account, app, kind=f"work_order_{action}", deed_uid=deed_uid)
