"""Roster-first selection for the optional building Fill Plot mode."""

from bisect import bisect_left, bisect_right
from dataclasses import replace
from itertools import accumulate

from .board import _worker_row, card_splinters
from .candidates import _eligible_card_rows_cached, _stage_asset_record, _time, candidate_edition, candidate_has_card_type, serialize_candidate
from .land199 import active as land199_active
from .land199_buildings import BUILDINGS, LEVELS, building_identity, building_level_limits, foreman_cap
from .metrics import land_ability_row
from praetoria.land_reallocate import bloodline_holder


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
            current.append({"asset_ref": ref, "base": record.get("land_base_pp") or record.get("base_pp") or 0,
                            "card_detail_id": record.get("card_detail_id"), "level": record.get("level")})
    return current


def unpaired_staked_bloodlines(report, plot, occupied, details):
    """Find staked holders who remain in the proposal and lack a matching companion."""
    roster = _seated_workers(report, plot, occupied)
    live_refs = {card["asset_ref"] for card in plot.cards}
    bloodlines = {}
    for card in roster:
        ref = card["asset_ref"]
        if ref not in live_refs:
            continue
        ability = bloodline_holder(card.get("card_detail_id"), card.get("level"), details)
        if not ability or not ability[1]:
            continue
        sub_type = ability[1]
        if not any(other is not card and details.get(other.get("card_detail_id"), {}).get("sub_type") == sub_type
                   for other in roster):
            bloodlines.setdefault(sub_type, set()).add(ref)
    return bloodlines


def protected_roster_workers(report, plot, occupied, details, *, building):
    """Keep the Foreman and the live workers that activate a bloodline bonus."""
    roster = _seated_workers(report, plot, occupied)
    protected = set()
    if building:
        _, foreman = foreman_cap(_roster_records(report, roster, details))
        if foreman:
            protected.add(str(foreman["asset_ref"]))
    for holder in roster:
        ability = bloodline_holder(holder.get("card_detail_id"), holder.get("level"), details)
        if not ability or not ability[0] or not ability[1]:
            continue
        companion = next((worker for worker in roster if worker is not holder
                          and details.get(worker.get("card_detail_id"), {}).get("sub_type") == ability[1]), None)
        if companion:
            protected.update((str(holder["asset_ref"]), str(companion["asset_ref"])))
    return protected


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


def _choose_preferred_workers(points, boosted, neutral, count, target):
    """Fill seats and reach the cap where possible, using the fewest other splinters."""
    groups = (
        [ref for ref in points if ref in boosted],
        [ref for ref in points if ref in neutral and ref not in boosted],
        [ref for ref in points if ref not in boosted and ref not in neutral],
    )
    count = min(count, len(points))
    if not count:
        return []
    reach = [list(accumulate((points[ref] for ref in reversed(refs[-count:])), initial=0))
             for refs in groups]
    best = None
    for other_count in range(min(count, len(groups[2])) + 1):
        for boosted_count in range(min(count - other_count, len(groups[0])) + 1):
            neutral_count = count - other_count - boosted_count
            if neutral_count > len(groups[1]):
                continue
            seats = (boosted_count, neutral_count, other_count)
            maximums = tuple(totals[n] for totals, n in zip(reach, seats))
            maximum = sum(maximums)
            meets_cap = maximum >= target
            key = (meets_cap, -other_count, boosted_count if meets_cap else maximum, boosted_count)
            if best is None or key > best[0]:
                best = (key, seats, maximums)
    if best is None:
        return []
    _, seats, maximums = best
    selected = []
    remaining = min(target, sum(maximums))
    for index, (refs, n) in enumerate(zip(groups, seats)):
        picked = [refs[i] for i in _choose_worker_indices([points[ref] for ref in refs], n,
                                                         remaining - sum(maximums[index + 1:]))]
        selected.extend(picked)
        remaining -= sum(points[ref] for ref in picked)
    return selected


def choose_building_workers(report, deed_uid, *, plots, details, player, now, settings,
                            occupied, open_slots, reserved, planning, level_cap, card_types, companion_types=()):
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
    neutral_refs = set()
    editions = set(settings.get("editions", ()))
    selected = settings.get("splinter")
    splinters = None if selected is None else set(selected.split(",")) - {""}
    boosted, neutral = settings["terrain_bonus_only"], settings["terrain_neutral"]
    for row in rows:
        ref = str(row.card.asset_ref or "")
        if not ref or ref in reserved or row.rental_kind:
            continue
        if not candidate_has_card_type(row, card_types) or editions and candidate_edition(row) not in editions:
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
        card_elements = [value.lower() for value in card_splinters(row.details, row.facts)]
        if splinters is not None and not splinters.intersection(card_elements[:1]):
            continue
        neutral_card = "neutral" in card_elements
        if (boosted and not neutral and terrain <= 0
                or neutral and not boosted and not neutral_card
                or terrain < 0 and not settings["allow_terrain_penalised"]):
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
        if neutral_card:
            neutral_refs.add(ref)
        pool[ref] = (row, terrain)

    refs = sorted(pool, key=lambda ref: (pool[ref][0].card.base, pool[ref][1] < 0, not pool[ref][0].cooldown.get("ready"), ref))
    picks = []

    def terrain_priority(ref):
        return 0 if pool[ref][1] > 0 else 1 if ref in neutral_refs else 2

    if not current_foreman and foremen:
        foreman = min(foremen, key=lambda ref: (
            boosted and neutral and terrain_priority(ref) == 2, -min(foremen[ref], level_cap),
            pool[ref][1] < 0, terrain_priority(ref) if boosted and neutral else 0, pool[ref][0].card.base, ref,
        ))
        current_limit = foremen[foreman]
        picks.append(foreman)
        refs.remove(foreman)
    elif not land_is_seated and not extra_land and land_refs:
        # A land card with incomplete BCX data can still occupy the one land-card seat.
        land_ref = min((ref for ref in refs if ref in land_refs),
                       key=terrain_priority if boosted and neutral else lambda ref: pool[ref][1] < 0)
        picks.append(land_ref)
        refs.remove(land_ref)
    if not extra_land:
        refs = [ref for ref in refs if ref not in land_refs]

    def select(limit, fixed, available):
        target = min(limit, level_cap) - sum(float(card.get("base") or 0) for card in current)
        target -= sum(pool[ref][0].card.base for ref in fixed)
        slots_left = len(open_slots) - len(fixed)
        if slots_left <= 0:
            return []
        if boosted and neutral:
            points = {ref: pool[ref][0].card.base for ref in available}
            return _choose_preferred_workers(points, {ref for ref in available if pool[ref][1] > 0},
                                             neutral_refs, slots_left, target)
        preferred = [ref for ref in available if pool[ref][1] >= 0]
        if len(preferred) >= slots_left and sum(pool[ref][0].card.base for ref in preferred[-slots_left:]) >= target:
            eligible = preferred
        else:
            eligible = available
        indices = _choose_worker_indices([pool[ref][0].card.base for ref in eligible], slots_left, target)
        return [eligible[i] for i in indices]

    def complete_roster(fixed, available):
        limit = max([current_limit, *(foremen.get(ref, 0) for ref in fixed)])
        selected = select(limit, fixed, available)
        # A newly selected land card can raise the cap. Retarget around that Foreman.
        stronger = max(selected, key=lambda ref: foremen.get(ref, 0), default=None)
        if stronger and min(foremen.get(stronger, 0), level_cap) > min(limit, level_cap):
            fixed = [*fixed, stronger]
            limit = foremen[stronger]
            available = [ref for ref in available if ref != stronger and min(foremen.get(ref, 0), level_cap) <= min(limit, level_cap)]
            selected = select(limit, fixed, available)
        return [*fixed, *selected], limit

    def sub_type(ref):
        return pool[ref][0].details.get("sub_type")

    companions = [ref for ref in refs if sub_type(ref) in companion_types]
    existing_companion = next((sub_type(ref) for ref in picks if sub_type(ref) in companion_types), None)
    if existing_companion:
        roster, _ = complete_roster(picks, [ref for ref in refs if sub_type(ref) != existing_companion])
    elif companions and len(picks) < len(open_slots):
        def companion_roster(companion):
            # Compare a complete roster in both cases. Extra cards of the selected
            # bloodline would obscure whether the smaller companion is sufficient.
            available = [ref for ref in refs if sub_type(ref) != sub_type(companion)]
            roster, limit = complete_roster([*picks, companion], available)
            base = sum(float(card.get("base") or 0) for card in current) + sum(pool[ref][0].card.base for ref in roster)
            key = (len(roster), min(level_cap, limit, base), -pool[companion][0].card.base)
            return key, roster

        weakest = min(companions, key=lambda ref: (pool[ref][0].card.base, terrain_priority(ref), ref))
        strongest = min(companions, key=lambda ref: (-pool[ref][0].card.base, terrain_priority(ref), ref))
        _, roster = max((companion_roster(ref) for ref in dict.fromkeys((weakest, strongest))), key=lambda case: case[0])
    else:
        roster, _ = complete_roster(picks, refs)
    plot_numbers = {str(row.get("deed_uid")): (row.get("facts") or {}).get("plot") for row in report.get("plots", [])}
    candidates = []
    for ref in roster:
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
        "building_fill": {"foreman": (foreman.get("name") or foreman.get("card_name") or "Assigned") if foreman else None,
                          "foreman_cap": foreman_limit, "level_cap": level_cap,
                          "base_pp_used": used, "slots_filled": len(cards), "slots_total": slots},
    }
