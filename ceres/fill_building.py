"""Roster-first selection for the optional building Fill Plot mode."""

from bisect import bisect_left, bisect_right
from dataclasses import replace

from .board import _worker_row
from .candidates import _eligible_card_rows_cached, _stage_asset_record, _time, candidate_has_card_type, serialize_candidate
from .land199 import active as land199_active
from .land199_buildings import BUILDINGS, LEVELS, building_identity, building_level_limits, foreman_cap
from .metrics import land_ability_row


def building_limits(plot_row):
    if land199_active():
        name, level = building_identity(plot_row.get("facts") or {})
        if name in BUILDINGS and level in LEVELS:
            slots, cap, _, _ = building_level_limits(name, level)
            return slots, cap
    return None


def _foreman_record(record, level, details):
    display = _worker_row(record, level, None, "known", details, [])
    # Keep ownership, rental and delegation fields for the shared foreman check.
    return {**record, **display}


def _roster_records(report, cards, details):
    records = []
    for card in cards:
        record = _stage_asset_record(report, card["asset_ref"])
        if record:
            records.append(_foreman_record(record, card.get("level") or record.get("level"), details))
    return records


def _seated_workers(report, plot, occupied):
    current_by_ref = {card["asset_ref"]: card for card in plot.cards}
    current = []
    for ref in occupied.values():
        if ref is None:
            continue
        if ref in current_by_ref:
            current.append(current_by_ref[ref])
        else:
            record = _stage_asset_record(report, ref) or {}
            current.append({"asset_ref": ref, "base": record.get("land_base_pp") or record.get("base_pp") or 0})
    return current


def building_land_refs(report, plot, occupied, details):
    workers = _seated_workers(report, plot, occupied)
    return {str(worker["asset_ref"]) for worker in _roster_records(report, workers, details)
            if worker.get("is_ability_holder")}


def _choose_worker_indices(points, count, target):
    """Fill all possible seats while keeping the strongest new worker as weak as possible."""
    count = min(count, len(points))
    if count == 0:
        return []
    selected = set(range(count))
    total = sum(points[:count])
    if total >= target:
        return sorted(selected)

    # The strongest `count` workers in each prefix bound what that prefix can reach.
    # Stop at the first viable PP tier so a stronger card is never used needlessly.
    window = total
    for last in range(count, len(points)):
        window += points[last] - points[last - count]
        if window >= target:
            break
    else:
        return list(range(len(points) - count, len(points)))

    best = list(range(last - count + 1, last + 1))
    best_total = window
    for _ in range(count):
        unused = [i for i in range(last + 1) if i not in selected]
        unused_pp = [points[i] for i in unused]
        upgrade = None
        remaining = target - total
        for old in sorted(selected):
            desired = points[old] + remaining
            for pos in (bisect_right(unused_pp, desired) - 1, bisect_left(unused_pp, desired)):
                if not 0 <= pos < len(unused):
                    continue
                new = unused[pos]
                if points[new] <= points[old]:
                    continue
                next_total = total + points[new] - points[old]
                distance = abs(next_total - target)
                if target <= next_total <= best_total:
                    best = sorted((selected - {old}) | {new})
                    best_total = next_total
                score = (next_total > target, distance, new, old)
                if upgrade is None or score < upgrade[0]:
                    upgrade = (score, old, new, next_total)
        if upgrade is None:
            break
        _, old, new, total = upgrade
        selected.remove(old)
        selected.add(new)
        if total >= target:
            if total <= best_total:
                best = sorted(selected)
            break
    return best


def choose_building_workers(report, deed_uid, *, plots, details, player, now, settings,
                            occupied, open_slots, reserved, planning, level_cap, card_types):
    if not open_slots:
        return [], 0
    plot = plots[deed_uid]
    current = _seated_workers(report, plot, occupied)
    records = _roster_records(report, current, details)
    current_limit, current_foreman = foreman_cap(records)
    extra_land = settings["extra_land_cards"]
    land_is_seated = any(worker.get("is_ability_holder") for worker in records)
    bucket = "all" if planning or settings["allow_staked"] else "idle"
    rows, _ = _eligible_card_rows_cached(report, details, player, now, "worker", bucket, plots)
    min_pp, max_pp = settings["min_pp"], settings["max_pp"]
    pool, land_refs, foremen = {}, set(), {}
    for row in rows:
        ref = str(row.card.asset_ref or "")
        if not ref or ref in reserved or row.rental_kind:
            continue
        if not candidate_has_card_type(row, card_types):
            continue
        if (min_pp is not None and row.card.base < min_pp) or (max_pp is not None and row.card.base > max_pp):
            continue
        cooldown = row.cooldown
        state = cooldown.get("state")
        ready_at = _time(cooldown.get("ready_at"))
        ready = cooldown.get("ready") or (ready_at is not None and ready_at <= now)
        if not ready and not (
            (state == "staked" and (planning or settings["allow_staked"]))
            or (state == "survival_locked" and settings["allow_survival"])
            or (state not in {"staked", "survival_locked"} and settings["allow_cooling"])
        ):
            continue
        terrain = plot.terrain(row.card.color, row.card.secondary_color)
        if settings["terrain_bonus_only"] and terrain <= 0:
            continue
        ability = land_ability_row(row.card.card_detail_id, row.card.level, details)
        if not settings["land_cards" if ability else "workers"]:
            continue
        if ability:
            if land_is_seated and not extra_land:
                continue
            limit, _ = foreman_cap([_foreman_record(row.facts, row.card.level, details)])
            land_refs.add(ref)
            if limit:
                foremen[ref] = limit
        pool[ref] = (row, terrain)

    refs = sorted(pool, key=lambda ref: (pool[ref][0].card.base, not pool[ref][0].cooldown.get("ready"), ref))
    picks = []
    if not current_foreman and foremen:
        foreman = min(foremen, key=lambda ref: (-min(foremen[ref], level_cap), pool[ref][0].card.base, ref))
        current_limit = foremen[foreman]
        picks.append(foreman)
        refs.remove(foreman)
    elif not land_is_seated and not extra_land and land_refs:
        # A land card with incomplete BCX data can still occupy the one land-card seat.
        land_ref = next(ref for ref in refs if ref in land_refs)
        picks.append(land_ref)
        refs.remove(land_ref)
    if not extra_land:
        refs = [ref for ref in refs if ref not in land_refs]

    def select(limit):
        target = min(limit, level_cap) - sum(float(card.get("base") or 0) for card in current)
        target -= sum(pool[ref][0].card.base for ref in picks)
        indices = _choose_worker_indices([pool[ref][0].card.base for ref in refs], len(open_slots) - len(picks), target)
        return [refs[i] for i in indices]

    selected = select(current_limit)
    # An opted-in land card can become the foreman. Retarget if that changes the cap
    # keeping that card in the proposal so the new target still applies.
    stronger = max(selected, key=lambda ref: foremen.get(ref, 0), default=None)
    if stronger and min(foremen.get(stronger, 0), level_cap) > min(current_limit, level_cap):
        picks.append(stronger)
        limit = min(foremen[stronger], level_cap)
        refs = [ref for ref in refs if ref != stronger and min(foremen.get(ref, 0), level_cap) <= limit]
        selected = select(foremen[stronger])
    picks.extend(selected)
    plot_numbers = {str(row.get("deed_uid")): (row.get("facts") or {}).get("plot") for row in report.get("plots", [])}
    candidates = []
    for ref in picks:
        row, terrain = pool[ref]
        candidates.append(serialize_candidate(replace(row, terrain=terrain, score=None), plot_numbers))
    return candidates, len(pool)


def building_fill_figures(report, cards, details, slots, level_cap):
    by_slot = {card["slot"]: card for card in cards if 1 <= (card.get("slot") or 0) <= slots}
    cards = list(by_slot.values())
    foreman_limit, foreman = foreman_cap(_roster_records(report, cards, details))
    cap = min(foreman_limit, level_cap)
    allocation = {}
    base = 0.0
    used = 0.0
    for card in sorted(cards, key=lambda card: card["slot"]):
        pp = float(card.get("base") or 0)
        counted = min(pp, max(0.0, cap - used))
        allocation[str(card["asset_ref"])] = counted
        base += pp
        used += counted
    return {
        "base_after": base, "after_cap": allocation, "base_cap": cap,
        "cap_room": max(0.0, cap - used), "cap_reached": bool(cap and used >= cap - 1e-6),
        "empty_slots_left": slots - len(cards),
        "building_fill": {"foreman": foreman.get("name") if foreman else None,
                          "foreman_cap": foreman_limit, "level_cap": level_cap,
                          "base_pp_used": used, "slots_filled": len(cards), "slots_total": slots},
    }
