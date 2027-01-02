"""Land 1.99 building calculations from the published whitepaper tables (15 Dec 2026 copy).

Sources: whitepaper Buildings vs Worksites, Foremen, Food, Elemental Affinities,
Refined Resource Production Costs and Item Production Costs (2026-12-15 copy).
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fides_land.ops import BUILDING_BOX_COST
from praetoria.land_deeds import WORKSITE_NAMES

LEVELS = {
    1: (10, 20_000, 3, 0), 2: (20, 40_000, 4, .10),
    3: (30, 60_000, 6, .20), 4: (40, 80_000, 8, .30),
    5: (50, 100_000, 10, .50),
}
AFFINITY = {
    'plains': ('Life', 'LATHEMEAL', 'QUARTZ', 'VIRTULIUM'),
    'hills': ('Life', 'LATHEMEAL', 'QUARTZ', 'VIRTULIUM'),
    'forest': ('Earth', 'BREAD', 'LIMESTONE', 'SEED'),
    'jungle': ('Earth', 'BREAD', 'LIMESTONE', 'SEED'),
    'mountain': ('Fire', 'FROXMASH', 'GRANITE', 'SPARKSTONE'),
    'badlands': ('Fire', 'FROXMASH', 'GRANITE', 'SPARKSTONE'),
    'river': ('Water', 'STEW', 'SANDSTONE', 'STORM'),
    'lake': ('Water', 'STEW', 'SANDSTONE', 'STORM'),
    'swamp': ('Death', 'PIE', 'HEMATITE', 'SOUL'),
    'bog': ('Death', 'PIE', 'HEMATITE', 'SOUL'),
    'desert': ('Dragon', 'DREIDAK', 'OBSIDIAN', 'HELIO'),
    'caldera': ('Dragon', 'DREIDAK', 'OBSIDIAN', 'HELIO'),
    'tundra': ('Neutral', 'KARNMIX', 'BASALT', 'ESSENCE'),
    'canyon': ('Neutral', 'KARNMIX', 'BASALT', 'ESSENCE'),
}
RECIPES = json.loads((Path(__file__).with_name('land199_recipes.json')).read_text())
CONSTRUCTION = json.loads((Path(__file__).with_name('land199_construction.json')).read_text())
STATIC_BUILDINGS = json.loads((Path(__file__).with_name('land199_buildings_static.json')).read_text())
STATIC_BY_NAME = {row['name']: row for row in STATIC_BUILDINGS}
BUILDINGS = tuple(RECIPES)
_static_levels = STATIC_BUILDINGS[0]['levels']
LEVELS = {row['level']: (row['worker_slots'], row['total_base_pp_cap'], row['max_queue_size'], -row['work_order_pp_discount']) for row in _static_levels}
BUILDING_NAMES = {name.lower().replace(' ', '_'): name for name in BUILDINGS}
BUILDING_SHORTHANDS = {row['shorthand']: row['name'] for row in STATIC_BUILDINGS}
WORKSITE_ALIASES = {name.lower(): name for name in WORKSITE_NAMES.values()}
FOOD_LABELS = {'GRAIN': 'Grain', 'LATHEMEAL': 'Lathemeal', 'BREAD': 'Elana Bread', 'FROXMASH': 'Froxmash',
               'STEW': 'Wrul Stew', 'PIE': 'Dekku Pie', 'DREIDAK': 'Dreidak Bites', 'KARNMIX': 'Karn Mix'}
STONE_LABELS = {'QUARTZ': 'Quartz', 'LIMESTONE': 'Limestone', 'GRANITE': 'Granite', 'SANDSTONE': 'Sandstone',
                'HEMATITE': 'Hematite', 'OBSIDIAN': 'Obsidian', 'BASALT': 'Basalt'}
MAGICAL_LABELS = {'VIRTULIUM': 'Virtulium', 'SEED': 'Ulana Seeds', 'SPARKSTONE': 'Sparkstone', 'STORM': 'Bottled Storms',
                  'SOUL': 'Reclaimed Souls', 'HELIO': 'Heliostones', 'ESSENCE': 'Essence'}


def _num(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def building_identity(facts: dict[str, Any]) -> tuple[str | None, int | None]:
    """Accept observed naming variants; unknown or malformed facts stay unclassified."""
    if not isinstance(facts, dict):
        return None, None
    name = None
    for field in ('building_type', 'building_name', 'structure_type', 'worksite_type', 'project_type'):
        raw = facts.get(field)
        if not isinstance(raw, str) or not raw.strip():
            continue
        key = raw.lower().replace('-', '_').strip().replace(' ', '_')
        if key.startswith('worksite_'):
            worksite = WORKSITE_NAMES.get(key.removeprefix('worksite_'))
            if worksite:
                return worksite, None
            key = key.removeprefix('worksite_')
        if key.startswith('building_'):
            key = key.removeprefix('building_')
        if field == 'project_type':
            match = re.fullmatch(r'([a-z_]+)_([1-5])', key)
            if match:
                key = match.group(1)
        name = BUILDING_SHORTHANDS.get(key) or BUILDING_NAMES.get(key)
        if name:
            break
        if key.replace('_', ' ') in WORKSITE_ALIASES:
            return WORKSITE_ALIASES[key.replace('_', ' ')], None
        if field == 'worksite_type' and key in WORKSITE_NAMES:
            return WORKSITE_NAMES[key], None
    level = None
    explicit_numeric = False
    for field in ('building_level', 'level', 'structure_level'):
        candidate = facts.get(field)
        if isinstance(candidate, bool):
            continue
        try:
            parsed = int(candidate)
        except (TypeError, ValueError, OverflowError):
            continue
        explicit_numeric = True
        if parsed in LEVELS:
            level = parsed
            break
    # The project suffix names the target of an active build, not a finished level.
    if level is None and not explicit_numeric and name and facts.get('is_construction') is not True:
        project = facts.get('project_type')
        if isinstance(project, str):
            match = re.fullmatch(r'building_([a-z_]+)_([1-5])', project.lower().strip())
            if match and (BUILDING_SHORTHANDS.get(match.group(1)) or BUILDING_NAMES.get(match.group(1))) == name:
                level = int(match.group(2))
    return name, level


def foreman_cap(workers: list[dict[str, Any]]) -> tuple[float, dict[str, Any] | None]:
    """Land-ability holder with largest CC/max CC ratio; foreman uses a worker slot."""
    best = None
    cap = 0.0
    for worker in workers:
        if (not worker.get('is_ability_holder') or worker.get('is_owned') is False
                or worker.get('rental_type') or worker.get('delegated_to')
                or worker.get('rental_direction') or worker.get('delegated') or worker.get('rented')):
            continue
        try:
            cc, maximum = float(worker['bcx']), float(worker['bcx_max'])
        except (KeyError, TypeError, ValueError):
            continue
        if maximum == 0 and worker.get('foil') in (3, 4):
            value = 100_000.0
        elif maximum <= 0 or cc <= 0:
            continue
        else:
            value = min(100_000.0, 100_000.0 * cc / maximum)
        if value > cap:
            best, cap = worker, value
    return cap, best


def _static_level_for(building, level):
    return next((row for row in (building or {}).get('levels', []) if row['level'] == level), None)


def _level_limits(static_level, level) -> tuple[int, float, int, float]:
    if static_level:
        return (static_level['worker_slots'], static_level['total_base_pp_cap'],
                static_level['max_queue_size'], -static_level['work_order_pp_discount'])
    return LEVELS[level]


def building_level_limits(name: str, level: int) -> tuple[int, float, int, float]:
    return _level_limits(_static_level_for(STATIC_BY_NAME.get(name), level), level)


def building_construction(facts: dict[str, Any]) -> dict[str, Any] | None:
    """A building being built or upgraded, in the shape the page uses for a structure change in progress.

    The game counts the work already done up to `last_updated_date` and adds the same PP every hour from there, so the
    progress is a straight line; `started_at` is where that line begins."""
    match = re.fullmatch(r"building_([a-z_]+)_construction_([1-5])", str(facts.get("project_type") or ""))
    name = BUILDING_SHORTHANDS.get(match.group(1)) if match and facts.get("is_construction") is True else None
    if not name:
        return None
    level = int(match.group(2))
    record = facts.get("building_construction") or {}
    known = isinstance(record, dict) and record.get("project_type") == facts.get("project_type")
    required, spent, rate = (_finite(record.get(key)) if known else None for key in ("pp_required", "pp_spent", "pp_staked"))
    stalled = known and rate is not None and rate <= 0
    ready_at = record.get("projected_end") if known and not stalled else None
    started_at = None
    if ready_at and required and rate:
        try:
            started_at = (datetime.fromisoformat(str(ready_at).replace("Z", "+00:00"))
                          - timedelta(hours=required / rate)).isoformat().replace("+00:00", "Z")
        except (ValueError, OverflowError):
            ready_at = None
    return {"kind": "building_construction", "to": match.group(1), "to_label": f"{name} {('I', 'II', 'III', 'IV', 'V')[level - 1]}",
            "building": {"name": name, "shorthand": match.group(1), "level": level},
            "started_at": started_at, "ready_at": ready_at, "pp_required": required, "pp_spent": spent, "pp_per_hour": rate,
            "stalled": stalled}


def project_staged_building(report: dict[str, Any], deed_uid: str, staged_building: str) -> dict[str, Any]:
    """Apply a staged building to a read-only preview without clearing its roster."""
    from .land199 import active

    shorthand, _, raw_level = staged_building.partition(":")
    target = BUILDING_SHORTHANDS.get(shorthand)
    plot = next((row for row in report.get("plots", []) if str(row.get("deed_uid")) == str(deed_uid)), None)
    if plot is None:
        raise KeyError(deed_uid)
    facts = plot.get("facts") or {}
    current, current_level = building_identity(facts)
    # A regular worksite can be replaced by a level-one building.
    current_building = current in STATIC_BY_NAME
    level_now = (current_level or 0) if current_building else 0
    if (not active() or not target or raw_level not in {"1", "2", "3", "4", "5"}
            or int(raw_level) not in {level_now, level_now + 1} or (current_building and current != target)):
        raise ValueError("Invalid staged building target")
    level = int(raw_level)
    if current_building and level == level_now:
        return report
    slots, cap, _, _ = building_level_limits(target, level)
    staking = plot.get("staking_facts") or {}
    powered = staking.get("is_power_core_staked") is True or staking.get("is_energized") is True
    projected = {
        **plot,
        "facts": {**facts, "building_type": target, "building_level": level, "worksite_type": target},
        "staking_facts": {**staking, "max_workers_allowed": slots if powered else 0, "total_base_pp_cap": cap},
        "worksite_facts": {**(plot.get("worksite_facts") or {}), "project_type": f"building_{shorthand}_{level}",
                           "resource_recipe": None},
        "diagnostics": [item for item in (plot.get("diagnostics") or [])
                        if not isinstance(item, dict) or item.get("type") != "no_worksite"],
    }
    return {**report, "plots": [projected if row is plot else row for row in report["plots"]]}


LITE_FOOD_DISCOUNT_PP_LIMIT = 20_000


def _finite(value: Any) -> float | None:
    number = _num(value)
    return number if number is not None and math.isfinite(number) else None


def lite_food_discount(staking: dict[str, Any]) -> float:
    """The Light Rationing discount the game applies: none above 20,000 Base PP, although the staking facts still list it."""
    base_pp = _finite(staking.get("total_base_pp_after_cap"))
    if base_pp is None or base_pp > LITE_FOOD_DISCOUNT_PP_LIMIT:
        return 0.0
    return _finite(staking.get("lite_food_discount")) or 0.0


def food_discount(staking: dict[str, Any]) -> float:
    """The plot's whole food discount as a negative fraction, by the game client's own rule (rounded, never below -0.99)."""
    return max(-0.99, round((_finite(staking.get("grain_food_discount")) or 0.0) + lite_food_discount(staking), 3))


def building_projection(name: str, level: int, terrain: str, workers: list[dict[str, Any]],
                        *, production_boost: float = 0, rarity_boost: float = 0,
                        status_boost: float = 0, dec_discount: float = 0,
                        plot_totals: dict[str, Any] | None = None, food_discount: float = 0) -> dict[str, Any]:
    """Return per-hour PP and one-unit order costs from the published tables.

    Per-worker terrain multipliers are reconstructed from the game's construction PP
    and post-cap base PP when both are available. Missing multipliers are explicit.
    """
    if name not in RECIPES or level not in LEVELS:
        raise ValueError('unknown building or level')
    affinity = AFFINITY.get(str(terrain).lower())
    if affinity is None:
        raise ValueError('unknown terrain')
    static_building = STATIC_BY_NAME.get(name)
    static_level = _static_level_for(static_building, level)
    slots, level_cap, queue, discount = _level_limits(static_level, level)
    foreman_limit, foreman = foreman_cap(workers)
    cap = min(level_cap, foreman_limit)
    remainder = cap
    used = sorted((w for w in workers if w.get('card_detail_id') != 505 and w.get('is_owned') is not False
                   and not w.get('rental_type') and not w.get('delegated_to')
                   and 1 <= int(w.get('slot') or 0) <= slots), key=lambda w: int(w['slot']))
    base_used = 0.0
    terrain_pp = 0.0
    terrain_known = True
    for worker in used:
        base = max(0.0, float(worker.get('base_pp') or 0))
        allocated = min(base, remainder)
        remainder -= allocated
        base_used += allocated
        post_cap = float(worker.get('base_pp_after_cap') or 0)
        construction = worker.get('construction_pp')
        if post_cap > 0 and construction is not None:
            terrain_pp += allocated * float(construction) / post_cap
        elif allocated:
            terrain_known = False
    available_base = sum(max(0.0, float(worker.get('base_pp') or 0)) for worker in used)
    boost = max(0.0, 1 + float(production_boost or 0) - float(rarity_boost or 0) - float(status_boost or 0))
    slots_used = len(used)
    pp_source = 'workers'
    if not used or not terrain_known:
        # Per-worker figures not loaded yet (the board's lean capture): the same rule on the plot's
        # own totals -- capped Base PP x the plot's measured terrain ratio (construction PP / Base PP).
        totals = plot_totals or {}
        base_total = _num(totals.get('total_base_pp'))
        after_cap = _num(totals.get('total_base_pp_after_cap')) or base_total
        construction_pp = _num(totals.get('total_construction_pp'))
        count = _num(totals.get('worker_count'))
        if not used and count is not None:
            slots_used = int(min(count, slots))
        if base_total is not None and after_cap and construction_pp is not None:
            base_used = min(base_total, cap)
            terrain_pp = base_used * construction_pp / after_cap
            terrain_known = True
            pp_source = 'plot'
    pp_per_hour = terrain_pp * boost if foreman and terrain_known else (0.0 if not foreman else None)
    food_symbol = 'GRAIN' if name == 'Mill' else affinity[1]
    # Whitepaper Food: 0.0025 Elemental Food per table PP (the Mill: 2 Grain per 400 PP = 0.005). The level
    # discount cuts effort, never food, so food per PP of actual effort is rate / (1 - discount).
    food_per_table_pp = .005 if name == 'Mill' else .0025
    food_factor = max(0.0, 1 + float(food_discount or 0))
    food_per_effort_pp = food_per_table_pp / (1 - discount) * food_factor
    orders = []
    for recipe in RECIPES[name]:
        if recipe['level'] > level:
            continue
        effort = recipe['pp'] * (1 - discount)
        hours = effort / pp_per_hour if pp_per_hour else None
        orders.append({**recipe, 'effort_pp': effort, 'hours': hours,
                       'units_per_hour': pp_per_hour / effort if pp_per_hour else None,
                       'food_per_unit': recipe['pp'] * food_per_table_pp * food_factor,
                       'food_symbol': food_symbol})
    # Each level lists only newly unlocked recipes. Keep the plot's biome only.
    order_recipes = {}
    for unlocked in (static_building or {}).get('levels', []):
        if unlocked['level'] > level:
            continue
        tables = {t['biome'].lower(): t['recipes'] for t in unlocked.get('recipes_per_biome', [])}
        for recipe in tables.get(terrain.lower(), tables.get('default', [])):
            order_recipes[recipe['output_symbol']] = recipe
    construction = dict(CONSTRUCTION[name][level - 1])
    if static_level:
        construction['construction_pp_required'] = static_level['construction_pp_required']
        construction['cost_per_biome'] = static_level['cost_per_biome']
        construction['total_base_pp_cap'] = static_level['total_base_pp_cap']
        construction['worker_slots'] = static_level['worker_slots']
        construction['max_queue_size'] = static_level['max_queue_size']
        construction['work_order_pp_boost'] = static_level['work_order_pp_boost']
        construction['work_order_pp_discount'] = static_level['work_order_pp_discount']
    return {
        'name': name, 'shorthand': static_building.get('shorthand') if static_building else name.lower().replace(' ', '_'),
        'can_specialize': bool(static_building and static_building.get('can_specialize')),
        'level': level, 'terrain': terrain, 'slots_used': slots_used, 'slots_total': slots,
        'box_cost': BUILDING_BOX_COST.get(level),
        'level_cap': level_cap, 'foreman_cap': foreman_limit, 'cap': cap,
        'foreman': foreman.get('name') if foreman else None,
        'foreman_asset_ref': foreman.get('asset_ref') if foreman else None,
        'foreman_limited_base_pp': max(0.0, min(level_cap, available_base) - base_used),
        'base_pp_used': base_used,
        'pp_per_hour': pp_per_hour, 'pp_source': pp_source, 'boost': boost,
        'queue_slots': queue, 'discount': discount,
        'food_symbol': food_symbol, 'food_label': FOOD_LABELS.get(food_symbol, food_symbol),
        # Construction food is always the affinity's Elemental Food, the Mill included (Grain cannot be used).
        'construction_food_symbol': affinity[1], 'construction_food_label': FOOD_LABELS[affinity[1]],
        'food_per_pp': food_per_table_pp, 'food_per_effort_pp': food_per_effort_pp, 'food_discount': float(food_discount or 0),
        'food_per_hour': pp_per_hour * food_per_effort_pp if pp_per_hour is not None else None,
        'dec_stake': max(0, 50_000 * (1 - dec_discount)), 'dec_discount': dec_discount,
        'affinity': affinity[0], 'stone_symbol': affinity[2], 'magical_symbol': affinity[3],
        'stone_label': STONE_LABELS[affinity[2]], 'magical_label': MAGICAL_LABELS[affinity[3]],
        'orders': orders, 'order_recipes': order_recipes, 'terrain_known': terrain_known,
        'construction': construction,
        'recipes_per_biome': static_level.get('recipes_per_biome', []) if static_level else [],
    }
