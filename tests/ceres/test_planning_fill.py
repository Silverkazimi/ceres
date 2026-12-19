from types import SimpleNamespace

from ceres import fill_plot


def test_planning_fill_uses_saved_structure_for_resource_slots_and_cap():
    from ceres.candidates import _plots_cached
    from ceres.capacity import potential_worker_capacity, structure_capacity_index
    from tests.ceres.test_in0267_board_plan_eval import DETAILS, PLOT_A, _report

    live = _report()
    live['plots'][0]['facts']['terrain'] = 'plains'
    worksite = fill_plot.planning_fill_report(live, PLOT_A, {'kind': 'worksite', 'target': 'grain'})
    assert worksite['plots'][0]['worksite_facts']['project_type'] == 'worksite_grain'
    assert live['plots'][0]['facts']['resource'] == 'GRAIN'

    building = fill_plot.planning_fill_report(live, PLOT_A, {'kind': 'building', 'target': 'Mill', 'level': 1})
    row = building['plots'][0]
    assert row['facts']['building_type'] == 'Mill'
    assert potential_worker_capacity(row, structure_capacity_index(building)) == 10
    assert _plots_cached(building, DETAILS)[PLOT_A].base_cap == 20_000
    assert live['plots'][0]['staking_facts']['total_base_pp_cap'] == 100_000


def test_planning_proposal_uses_live_staked_card_not_in_setup_and_reserves_setup_card(monkeypatch):
    report = {
        'generated_at': 'stamp',
        'plots': [{'deed_uid': 'target', 'staking_facts': {'worker_count': 1, 'is_runi_staked': True,
                   'is_power_core_staked': True, 'is_energized': True, 'total_harvest_pp': 5,
                   'total_base_pp_cap': 100000}, 'worksite_facts': {'project_type': 'worksite_grain'}}],
        'workers': [
            {'asset_ref': 'used', 'stake_ref_uid': 'other', 'name': 'Used'},
            {'asset_ref': 'staked-live', 'stake_ref_uid': 'target', 'name': 'Available in setup'},
        ],
        'bonus_assets': [],
    }
    target = fill_plot.planning_fill_report(report, 'target')
    assert report['workers'][1]['stake_ref_uid'] == 'target'
    assert all(worker['stake_ref_uid'] is None for worker in target['workers'])
    assert target['plots'][0]['staking_facts']['worker_count'] == 0
    plot = SimpleNamespace(cards=[], base_cap=100000, terrain=lambda *_: 0.0)
    monkeypatch.setattr(fill_plot, '_plots_cached', lambda *_: {'target': plot})
    monkeypatch.setattr(fill_plot, 'potential_worker_capacity', lambda *_: 1)
    monkeypatch.setattr(fill_plot, 'powered_worker_slots', lambda *_: 1)
    monkeypatch.setattr(fill_plot, '_priced', lambda _report, _deed, moves, _details, _plots: float(len(moves)))
    seen = []

    def ranked(_report, _deed, group, **kwargs):
        if group != 'worker':
            return {'total': 0, 'candidates': []}
        seen.append(kwargs)
        candidates = [{'asset_ref': ref, 'name': ref, 'base_pp': 1000, 'splinter': 'fire',
                       'cooldown': {'ready': False, 'state': 'staked'}}
                      for ref in ('used', 'staked-live') if ref not in kwargs['reserved_asset_refs']]
        return {'total': len(candidates), 'candidates': candidates}

    monkeypatch.setattr(fill_plot, 'rank_candidates', ranked)
    proposal = fill_plot.propose_fill(target, 'target', player='owner',
        settings=fill_plot.clean_settings({'runis': False, 'totems': False, 'titles': False,
                                          'power_cores': False, 'keep_current': True}),
        planned_moves=[], excluded_asset_refs={'used'}, details_by_id={}, planning=True)
    assert [move['asset_ref'] for move in proposal['moves']] == ['staked-live']
    assert seen[0]['include_on_land'] is True
    assert seen[0]['include_cooling'] is True  # ranker must pass staked candidates to Fill's state filter
    assert seen[0]['bucket'] == 'all'


def test_live_fill_defaults_unchanged():
    settings = fill_plot.clean_settings({})
    assert settings['allow_staked'] is False
    assert settings['allow_cooling'] is False
    assert settings['allow_survival'] is False


def test_planning_dispatch_and_fill_next_never_toggle_picker_or_stage():
    from pathlib import Path
    root = Path(__file__).parents[2]
    actions = (root / 'ceres/static/picker-actions.js').read_text()
    dispatch = actions[actions.index('async function handlePlanningSlotAction('):actions.index('async function fillNextPlanningSlot(')]
    assert "kind === 'fill_plot' || kind === 'fill'" in dispatch
    assert dispatch.index("kind === 'fill_plot' || kind === 'fill'") < dispatch.index('PLANNING_PICK_ACTIONS.has(kind)')
    next_slot = actions[actions.index('async function fillNextPlanningSlot('):actions.index('export function handlePickerFilter(')]
    assert 'placePlanningFill' in next_slot
    assert 'limit: 1' in next_slot
    assert 'openPicker(' not in next_slot
    assert 'closePicker' not in next_slot
    assert 'stageForSlot' not in next_slot
    assert 'requestWallet' not in next_slot
    modal = (root / 'ceres/static/fill-plot.js').read_text()
    planning_accept = modal[modal.index('  if (M.planning) {', modal.index('async function acceptProposal()')):
                            modal.index('  if (BOARD?.generated_at !== proposal.generated_at)', modal.index('async function acceptProposal()'))]
    assert 'placePlanningFill' in planning_accept
    assert 'stageForSlot' not in planning_accept
    assert 'requestWallet' not in planning_accept


def test_planning_fill_can_replace_planned_worker_with_cap_room_released(monkeypatch):
    report = {'generated_at': 'stamp', 'plots': [{'deed_uid': 'target',
        'staking_facts': {'total_base_pp_cap': 10, 'total_harvest_pp': 0},
        'worksite_facts': {'project_type': 'worksite_grain'}}],
        'workers': [{'asset_ref': 'old', 'base_pp': 9, 'stake_ref_uid': None, 'name': 'Old'}],
        'bonus_assets': []}
    plot = SimpleNamespace(cards=[], base_cap=10, terrain=lambda *_: 0.0)
    monkeypatch.setattr(fill_plot, '_plots_cached', lambda *_: {'target': plot})
    monkeypatch.setattr(fill_plot, 'potential_worker_capacity', lambda *_: 1)
    monkeypatch.setattr(fill_plot, 'powered_worker_slots', lambda *_: 1)
    monkeypatch.setattr(fill_plot, '_priced', lambda _report, _deed, moves, _details, _plots: float(len(moves)))
    monkeypatch.setattr(fill_plot, 'rank_candidates', lambda _report, _deed, group, **_kwargs: {
        'total': 1 if group == 'worker' else 0,
        'candidates': [{'asset_ref': 'new', 'name': 'New', 'base_pp': 8, 'splinter': 'fire',
                        'cooldown': {'ready': True}}] if group == 'worker' else []})
    proposal = fill_plot.propose_fill(report, 'target', player='owner',
        settings=fill_plot.clean_settings({'runis': False, 'totems': False, 'titles': False,
                                          'power_cores': False, 'keep_current': False}),
        planned_moves=[{'group_id': 'worker', 'slot_index': 0, 'action': 'stake',
                        'asset_ref': 'old', 'evict_asset_ref': None}],
        details_by_id={}, planning=True)
    assert [(move['action'], move['evict_asset_ref'], move['asset_ref']) for move in proposal['moves']] == [('replace', 'old', 'new')]
    assert proposal['base_after'] == 8


def test_proposal_route_separates_setup_from_live_stage(monkeypatch):
    import asyncio
    import json
    from ceres import routes_fill_plot as route

    report = {'generated_at': 'stamp', 'plots': [{'deed_uid': 'target', 'staking_facts': {'worker_count': 1}}],
              'workers': [{'asset_ref': 'staked-live', 'stake_ref_uid': 'target'}], 'bonus_assets': []}
    async def inline_thread(fn, *args):
        return fn(*args)
    monkeypatch.setattr(route.asyncio, 'to_thread', inline_thread)
    monkeypatch.setattr(route, '_require_same_origin', lambda _request: None)
    monkeypatch.setattr(route, 'player_for_request', lambda *_args: 'owner')
    monkeypatch.setattr(route, '_config', lambda _request: None)
    monkeypatch.setattr(route, '_read_snapshot_or_503', lambda *_args: (report, None))
    monkeypatch.setattr(route.capture_mod, 'load_card_pool', lambda captured: captured)
    monkeypatch.setattr(route, 'load_details_by_id', lambda: {})
    calls = []

    def propose(captured, _deed, **kwargs):
        calls.append((captured, kwargs))
        return {'moves': [], 'search': {}, 'generated_at': 'stamp'}

    monkeypatch.setattr(route, 'propose_fill', propose)

    class Request:
        def __init__(self, body):
            self.body = body
        async def json(self):
            return self.body

    planning_body = {'capture_generated_at': 'stamp', 'planning_placements': [
        {'deed_uid': 'other', 'group_id': 'worker', 'slot_index': 0, 'asset_ref': 'used'},
        {'deed_uid': 'target', 'group_id': 'worker', 'slot_index': 0, 'asset_ref': 'planned'},
    ]}
    response = asyncio.run(route.post_fill_proposal('target', Request(planning_body)))
    assert json.loads(response.body)['moves'] == []
    captured, kwargs = calls[-1]
    assert kwargs['planning'] is True
    assert kwargs['planned_moves'] == [{'group_id': 'worker', 'slot_index': 0, 'action': 'stake',
                                         'asset_ref': 'planned', 'evict_asset_ref': None}]
    assert kwargs['excluded_asset_refs'] == {'used', 'planned'}
    assert captured['workers'][0]['stake_ref_uid'] is None
    assert report['workers'][0]['stake_ref_uid'] == 'target'

    asyncio.run(route.post_fill_proposal('target', Request({'capture_generated_at': 'stamp',
        'planned_moves': [], 'reserved_asset_refs': ['live-staged']})))
    captured, kwargs = calls[-1]
    assert kwargs['planning'] is False
    assert kwargs['excluded_asset_refs'] == {'live-staged'}
    assert captured['workers'][0]['stake_ref_uid'] == 'target'
