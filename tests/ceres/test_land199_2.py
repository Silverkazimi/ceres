""": table-number and structure checks for the 1.99 board preview."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ceres.land199_buildings import AFFINITY, BUILDINGS, CONSTRUCTION, LEVELS, RECIPES, building_projection
from ceres.worksite_swap import build_swap_targets, legal_targets

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('terrain,element,magical', [
    ('Plains', 'life', 'virtulium'), ('Forest', 'earth', 'seed'), ('Mountain', 'fire', 'sparkstone'),
    ('Swamp', 'water', 'storm'), ('Bog', 'death', 'soul'), ('Canyon', 'dragon', 'helio'),
])
def test_magical_worksite_follows_the_plots_infusion_not_its_terrain(monkeypatch, terrain, element, magical):
    # Whitepaper Resource Production: "a Shadow Siphon may only be constructed on a Magical land plot that contains
    # Reclaimed Souls"; Elemental Affinities: a Swamp can be magical with Bottled Storms (Storm Voltaic).
    monkeypatch.setenv('CERES_LAND199', '1')
    assert legal_targets(terrain, None, 'magical', element)[1:] == [magical, 'sps']
    assert legal_targets(terrain, None, 'natural', '')[1:] == ['sps']


def test_outpost_only_on_occupied_and_old_worksites_gone(monkeypatch):
    # Resource Production: "an Outpost may only be constructed on an Occupied land plot"; Research Hut and
    # Aura Lab worksites are discontinued with the buildings release.
    monkeypatch.setenv('CERES_LAND199', '1')
    assert legal_targets('Tundra', None, 'occupied', '') == ['wood', 'essence', 'sps']
    for status in ('natural', 'magical', 'occupied'):
        assert not {'research', 'aura'} & set(legal_targets('Plains', None, status, 'life'))
    legacy = build_swap_targets(terrain='Mountain', current_resource='research', status='magical', magic_type='fire',
        total_construction_pp=100_000, total_boost=0, deed_status_token_boost=0, total_work_per_hour=10)
    assert legacy[0]['target'] == 'research' and legacy[0]['is_current']
    assert [tile['target'] for tile in legacy if not tile['is_current']] == ['iron', 'sparkstone', 'sps']


def test_affinity_table_for_all_terrains():
    # Elemental Affinities table (building food, stone, magical input by terrain).
    expected = {'plains': 'VIRTULIUM', 'hills': 'VIRTULIUM', 'forest': 'SEED', 'jungle': 'SEED', 'mountain': 'SPARKSTONE',
                'badlands': 'SPARKSTONE', 'river': 'STORM', 'lake': 'STORM', 'swamp': 'SOUL', 'bog': 'SOUL',
                'desert': 'HELIO', 'caldera': 'HELIO', 'tundra': 'ESSENCE', 'canyon': 'ESSENCE'}
    assert {k: v[3] for k, v in AFFINITY.items()} == expected


def test_board_terrain_food_shows_native_and_plot_specific_outputs(monkeypatch, report):
    from ceres.board import project_board

    monkeypatch.setenv('CERES_LAND199', '1')
    plot = report['plots'][0]
    plot['facts'].update(terrain='Mountain', status='magical', magic_type='fire')
    row = next(item for item in project_board(report, lean=True)['plots'] if item['deed_uid'] == plot['deed_uid'])
    assert row['terrain_food'] == {'element': 'Fire', 'food': 'FROXMASH', 'outputs': [
        {'worksite': 'Ore Mine', 'resources': ['IRON', 'TIN', 'COPPER', 'RHODIUM', 'VANADIUM']},
        {'worksite': 'Ember Forge', 'resources': ['SPARKSTONE']},
    ]}


def test_worksite_mint_rates_and_food(monkeypatch):
    # Whitepaper Production Rates and Food tables: 100k boosted PP -> 100 magical/hr or 10 Essence/hr.
    monkeypatch.setenv('CERES_LAND199', '1')
    tiles = build_swap_targets(terrain='Plains', current_resource=None, status='magical', magic_type='life',
        total_construction_pp=100_000, total_boost=0, deed_status_token_boost=0, total_work_per_hour=0, base_pp=50_000, efficiency=1)
    magical = next(t for t in tiles if t['target'] == 'virtulium')
    assert magical['rate']['value'] == 100
    assert magical['food_per_hour'] == 500
    assert magical['needs_inputs'] == ['grain']
    tiles = build_swap_targets(terrain='Tundra', current_resource=None, status='occupied', total_construction_pp=100_000,
        total_boost=0, deed_status_token_boost=0, total_work_per_hour=0)
    assert next(t for t in tiles if t['target'] == 'essence')['rate']['value'] == 10
    # Shard Mines in 1.99 take Wood and Stone only (no Iron).
    assert next(t for t in tiles if t['target'] == 'sps')['needs_inputs'] == ['grain', 'wood', 'stone']


def test_ore_mix_is_all_five_and_range_not_guessed_point(monkeypatch):
    # Whitepaper Mining Ores table: at 100k Base PP, 50–70% Iron, 1–3% Vanadium.
    monkeypatch.setenv('CERES_LAND199', '1')
    tiles = build_swap_targets(terrain='Mountain', current_resource=None, status='natural', total_construction_pp=100_000,
        total_boost=0, deed_status_token_boost=0, total_work_per_hour=0, base_pp=100_000)
    mine = next(t for t in tiles if t['target'] == 'iron')
    assert mine['rate']['value'] == 50 and mine['rate']['unit'] == 'ore/hr'
    assert set(mine['ore_mix']) == {'IRON', 'TIN', 'COPPER', 'RHODIUM', 'VANADIUM'}
    assert (mine['ore_mix']['IRON']['min'], mine['ore_mix']['IRON']['max']) == (50, 70)
    assert (mine['ore_mix']['VANADIUM']['min'], mine['ore_mix']['VANADIUM']['max']) == (1, 3)


def _workers(n=50, foreman=True):
    return [dict(slot=i+1, name='Foreman' if i == 0 else f'Worker {i}', base_pp=1000,
                 base_pp_after_cap=1000, construction_pp=1100, is_ability_holder=foreman and i == 0,
                 bcx=400 if i == 0 else 1, bcx_max=400 if i == 0 else 1) for i in range(n)]


def test_building_level_caps_foreman_and_fifty_slots():
    # Whitepaper Buildings vs Worksites level table and Foremen CC cap table.
    for level, (slots, cap, queue, discount) in LEVELS.items():
        target = building_projection('Foundry', level, 'Plains', _workers())
        assert (target['slots_total'], target['level_cap'], target['queue_slots'], target['discount']) == (slots, cap, queue, discount)
        assert target['slots_used'] == slots and target['cap'] == cap
        assert target['pp_per_hour'] == pytest.approx(min(slots * 1000, cap) * 1.1)
    target = building_projection('Foundry', 5, 'Plains', _workers(foreman=False))
    assert target['foreman'] is None and target['cap'] == 0 and target['pp_per_hour'] == 0
    half = _workers(); half[0]['bcx'] = 200
    target = building_projection('Foundry', 5, 'Plains', half)
    assert target['foreman_cap'] == 50_000 and target['cap'] == 50_000


def test_one_unit_order_costs_and_food_are_undiscounted():
    # Whitepaper Refined Resource Production Costs: Foundry Iron Bars = 1k PP, 2.5 food, 10 ore.
    target = building_projection('Foundry', 5, 'Plains', _workers())
    iron = next(r for r in target['orders'] if r['name'] == 'Iron Bars')
    assert iron['effort_pp'] == 500 and iron['inputs'] == {'Elemental Food': '2.5', 'Wood': '1', 'Ore': '10 Iron Ore'}
    assert iron['hours'] == pytest.approx(500/55_000)
    assert target['food_symbol'] == 'LATHEMEAL' and target['dec_stake'] == 50_000
    # Mill costs: 400 PP, 2 Grain worker food and 5 Grain ingredient (7 total).
    mill = building_projection('Mill', 1, 'Plains', _workers(10))
    meal = next(r for r in mill['orders'] if r['name'] == 'Lathemeal')
    assert meal['pp'] == 400 and meal['inputs']['Food (Grain)'] == '2' and meal['inputs']['Grain'] == '5'
    assert mill['food_symbol'] == 'GRAIN'
    assert set(RECIPES) == set(BUILDINGS) and len(RECIPES) == 8


def test_construction_costs_by_building_and_level():
    # Whitepaper Building Construction Costs: each row is incremental, blanks inherit Mill.
    mill = CONSTRUCTION['Mill'][0]
    assert mill['Production Points (PP)'] == 1_000_000 and mill['DEC'] == 1_000
    assert CONSTRUCTION['Sawmill'][0]['Planks'] == mill['Planks'] == 1_000
    assert CONSTRUCTION['Foundry'][4]['Tin Bars'] == 2_000
    assert CONSTRUCTION['Foundry'][4]['Vanadium Bars'] == 0  # Explicit "none".
    assert CONSTRUCTION['Aura Lab'][0]['Production Points (PP)'] == 1_500_000
    assert CONSTRUCTION['Aura Lab'][2]['Permit Item (PERMIT.AL)'] == 1
    aura3 = building_projection('Aura Lab', 3, 'Plains', _workers())['construction']
    assert aura3['Permit Item (PERMIT.AL)'] == 1 and 'Blueprint' not in aura3
    assert CONSTRUCTION['Arcane Dispensary'] == CONSTRUCTION['Artifice Assembly']
    target = building_projection('Foundry', 5, 'Plains', _workers())
    assert target['construction']['Production Points (PP)'] == 24_000_000


def test_building_identity_maps_site_fields_and_keeps_unknown_unclassified():
    from ceres.land199_buildings import building_identity
    assert building_identity({'project_type': 'building_arcane_dispensary', 'level': 2}) == ('Arcane Dispensary', 2)
    assert building_identity({'worksite_type': 'Sky Nimbus'}) == ('Sky Nimbus', None)
    assert building_identity({'structure_type': 'Aura Lab'}) == ('Aura Lab', None)
    assert building_identity({'project_type': 'building_unreleased_type'}) == (None, None)


def test_finished_tower_identity_and_near_misses():
    from ceres.land199_buildings import building_identity

    deed = {'building_type': 'tower', 'structure_type': 'Runology Tower',
            'project_type': 'building_tower_2', 'is_construction': False,
            'stats': {'building_in_box': True}}
    assert building_identity(deed) == ('Runology Tower', 2)
    assert building_identity({**deed, 'building_type': 'unknown'}) == ('Runology Tower', 2)
    assert building_identity({**deed, 'building_type': 'unknown', 'structure_type': 'Unknown Tower',
                              'project_type': 'building_unknown_2'})[0] is None
    assert building_identity({**deed, 'building_level': 3}) == ('Runology Tower', 3)
    assert building_identity({**deed, 'building_level': 9}) == ('Runology Tower', None)
    from ceres.land199_buildings import STATIC_BUILDINGS
    for building in STATIC_BUILDINGS:
        assert building_identity({'building_type': building['shorthand'],
                                  'project_type': f"building_{building['shorthand']}_1"}) == (building['name'], 1)
    for project in ('building_tower_0', 'building_tower_6', 'building_tower_02',
                    'building_tower_2_extra', 'building_unknown_2'):
        assert building_identity({**deed, 'project_type': project})[1] is None
    assert building_identity({**deed, 'is_construction': True}) == ('Runology Tower', None)


def test_tower_survives_lean_board_and_expanded_plot(monkeypatch, report):
    from ceres.board import project_board, project_single_plot

    monkeypatch.setenv('CERES_LAND199', '1')
    plot = report['plots'][0]
    plot['facts'].update({'building_type': 'tower', 'structure_type': 'Runology Tower',
                          'project_type': 'building_tower_2', 'building_level': None,
                          'terrain': 'Plains', 'status': 'natural', 'is_construction': False,
                          'deed_stats': {'building_in_box': True}})
    uid = plot['deed_uid']
    lean = next(row for row in project_board(report, lean=True)['plots'] if row['deed_uid'] == uid)
    expanded = project_single_plot(report, uid)
    for row in (lean, expanded):
        assert (row['building']['name'], row['building']['level']) == ('Runology Tower', 2)
        assert row['is_construction'] is False
        assert 'building_in_box' in row['badges']
        assert row['building']['orders']
    from ceres.building_broadcast import build_work_order_preview
    preview = build_work_order_preview(report, uid, account='player0006', action='place',
                                       body={'symbol': 'RESEARCH', 'qty': 1})
    assert preview['kind'] == 'work_order_place'


def test_in_progress_construction_stays_in_progress(monkeypatch, report):
    from ceres.board import project_board, project_single_plot
    from ceres.building_broadcast import build_work_order_preview
    from fides_land.ops import LandOpError

    monkeypatch.setenv('CERES_LAND199', '1')
    plot = report['plots'][0]
    plot['facts'].update({'building_type': 'tower', 'structure_type': 'Runology Tower',
                          'project_type': 'building_tower_2', 'building_level': None,
                          'terrain': 'Plains', 'status': 'natural', 'is_construction': True,
                          'deed_stats': {'building_in_box': True}})
    uid = plot['deed_uid']
    for row in (next(row for row in project_board(report, lean=True)['plots'] if row['deed_uid'] == uid),
                project_single_plot(report, uid)):
        assert row['is_construction'] is True
        assert row['building'] is None
    for action in ('place', 'claim'):
        with pytest.raises(LandOpError, match='completed building'):
            build_work_order_preview(report, uid, account='player0006', action=action,
                                     body={'symbol': 'GRAIN', 'qty': 1})


def test_unfinished_tower_footer_keeps_construction_text():
    from .vm_context import run_in_module_context

    run_in_module_context(r"""
const row = {deed_uid: 'tower-building', is_construction: true,
  building: {name: 'Runology Tower', level: 2, pp_per_hour: 100},
  pending_change: {project_id: 'build-2', to: 'tower', to_label: 'Runology Tower',
    started_at: new Date().toISOString(), ready_at: new Date(Date.now() + 3600000).toISOString()},
  harvest: {state: 'construction'}};
const html = harvestBarHtml(row, {cog: true});
if (html.includes('100 PP/hr') || !html.includes('Runology Tower') || !html.includes('harvest-bar-build'))
  throw Error(`Unfinished tower shown as completed: ${html}`);
""")


def test_unknown_structure_stays_unclassified_on_board(monkeypatch, report):
    from ceres.board import project_board, project_single_plot

    monkeypatch.setenv('CERES_LAND199', '1')
    plot = report['plots'][0]
    plot['facts'].update({'building_type': 'unknown', 'structure_type': 'Unknown Tower',
                          'project_type': 'building_unknown_2', 'building_level': None,
                          'terrain': 'Plains', 'status': 'natural', 'is_construction': False})
    uid = plot['deed_uid']
    lean = next(row for row in project_board(report, lean=True)['plots'] if row['deed_uid'] == uid)
    expanded = project_single_plot(report, uid)
    assert lean['building'] is None
    assert expanded['building'] is None


def test_building_discount_excludes_removed_bonuses_and_dark_stake():
    # Whitepaper Buildings vs Worksites: no plot rarity or Runi boost, Dark Discount applies to 50k stake.
    target = building_projection('Foundry', 5, 'Plains', _workers(), production_boost=.3,
                                 rarity_boost=.1, dec_discount=.5)
    assert target['pp_per_hour'] == pytest.approx(55_000 * 1.2)
    assert target['dec_stake'] == 25_000


def test_building_picker_uses_wrapped_full_size_worker_tiles():
    editor = (ROOT / 'ceres/static/editor.js').read_text()
    css = (ROOT / 'ceres/static/ceres.css').read_text()
    # A building at cap zero still keeps its own header and Work orders action
    # the flowing slot groups continue to use their real capacity.
    assert "buildingCapacity = !!renderRow.building && !!worker" in editor
    assert "group.capacity > 20 && !row.building" in editor
    assert "slot-batch" not in css
    # One sideways strip of full-size tiles replaced the five-column grid with its own height limit.
    start = css.index('.slot-editor.is-expanded-capacity .editor-band .slot-group[data-group-id="worker"] > .slot-grid {')
    strip = css[start:css.index("}", start)]
    assert all(rule in strip for rule in ("display: flex;", "flex-wrap: nowrap;", "overflow: auto hidden;"))
    tile = css.index('.slot-editor.is-expanded-capacity .slot-group[data-group-id="worker"] .slot-grid > :is(')
    assert "flex: 0 0 var(--slot-w);" in css[tile:css.index("}", tile)]
    assert 'grid-template-columns: repeat(5, 6.7rem)' not in css


def test_wallet_icons_keep_one_horizontal_row():
    css = (ROOT / 'ceres/static/ceres.css').read_text()
    wallet = (ROOT / 'ceres/static/wallet-resources.js').read_text()
    assert '.wallet-tabs--icons { display: flex; flex-wrap: nowrap; overflow-x: auto;' in css
    assert 'wallet-resource-group' not in wallet and 'wallet-tab-amount' not in wallet
    for name in ('mobile-plot.css', 'card-browser.css'):
        text = (ROOT / 'ceres/static' / name).read_text()
        assert '#regional-dec-drawer .wallet-tabs--icons { display: flex; flex-wrap: nowrap; overflow-x: auto;' in text




def test_building_food_per_hour_counts_the_discount_on_effort_only():
    # Food page: 0.0025 Elemental Food per PP; Buildings vs Worksites: the level discount cuts effort, not food.
    # Level-5 Foundry, 50 x 1,000 Base PP, terrain x1.1: 55,000 PP/h; an Iron Bar is 500 PP of effort and eats 2.5
    # food, so 110 bars/h x 2.5 = 275 food/h (= 55,000 x 0.0025 / 0.5).
    target = building_projection('Foundry', 5, 'Plains', _workers())
    assert target['food_per_hour'] == pytest.approx(275)
    iron = next(r for r in target['orders'] if r['name'] == 'Iron Bars')
    assert iron['units_per_hour'] == pytest.approx(110) and iron['food_per_unit'] == pytest.approx(2.5)
    # Mill: 2 Grain per 400 PP of table effort = 0.005 per PP; level 4 (-30%).
    mill = building_projection('Mill', 4, 'Canyon', _workers(10))
    assert mill['food_symbol'] == 'GRAIN' and mill['food_per_hour'] == pytest.approx(11_000 * .005 / .7)
    assert mill['construction_food_symbol'] == 'KARNMIX'  # construction food is never Grain


def test_building_pp_from_plot_totals_when_worker_rows_are_not_loaded():
    # The lean board has no per-worker PP: the same rule on the plot's totals (capped base x terrain ratio).
    workers = [dict(name='Foreman', is_ability_holder=True, bcx=400, bcx_max=400)]
    target = building_projection('Foundry', 5, 'Tundra', workers, plot_totals={
        'total_base_pp': 50_000, 'total_base_pp_after_cap': 50_000, 'total_construction_pp': 50_000, 'worker_count': 50})
    assert (target['pp_per_hour'], target['slots_used'], target['pp_source']) == (50_000, 50, 'plot')
    assert target['food_per_hour'] == pytest.approx(250) and target['dec_stake'] == 50_000
    capped = building_projection('Foundry', 1, 'Tundra', workers, plot_totals={
        'total_base_pp': 50_000, 'total_base_pp_after_cap': 50_000, 'total_construction_pp': 55_000, 'worker_count': 10})
    assert capped['pp_per_hour'] == pytest.approx(20_000 * 1.1)


def test_land199_worksite_signing_uses_published_op_names():
    from fides_land.ops import worksite_change_op
    for target in ('virtulium', 'seed', 'sparkstone', 'storm', 'soul', 'helio', 'essence'):
        # Resource Production (1.99): elemental worksites require matching magical infusion; Outpost requires Occupied.
        magic = dict(virtulium='life', seed='earth', sparkstone='fire', storm='water', soul='death', helio='dragon')
        op = worksite_change_op('I-1', 'PR-1', target=target, terrain='Plains', current_resource='GRAIN',
                                account='a', app='ceres/1.3.20', eligible=True, time_crystals=0, land199=True,
                                plot_status='occupied' if target == 'essence' else 'magical', magic_type=magic.get(target))
        assert op.json_payload['op'] == f'worksite_{target}_construction'




