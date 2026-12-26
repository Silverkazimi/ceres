""": live-shaped five-ore receipts and range-only harvest previews."""
import json
from pathlib import Path
from datetime import datetime, timezone

import pytest
from ceres import harvest, receipt_model
from .vm_context import run_in_module_context
from .ore_cases import EXPECTED, FOOD, TOTAL, DISPLAY_CHILD, DISPLAY_PARENT, lookup, rewards_data, preview_data

ROOT = Path(__file__).parents[2]


def row():
    return receipt_model.harvest_rows(lookup()['trx_info']['result'])[0]


def header(info):
    return {'tx_id': info['id'], 'player': info['player'], 'custom_json_id': 'sm_land_operation',
            'payload': json.loads(info['data'])}


def projection(monkeypatch, pp=100000):
    monkeypatch.setenv('CERES_LAND199', '1')
    return harvest.project_harvest_plot({'deed_uid': 'I-TEST-ORE-1',
        'facts': {'region': 'PR-BRL-41', 'worksite_type': 'Ore Mine'},
        'staking_facts': {'total_base_pp_after_cap': pp},
        'worksite_facts': {'token_symbol': 'IRON', 'is_harvesting': True,
            'last_action_time': '2026-12-16T00:00:00Z', 'hours_since_last_op': 1,
            'projected_amount_received': 100, 'rewards_per_hour': 50,
            'grain_req_per_hour': 1000, 'grain_required': 1000, 'resource_recipe': []}})


def test_lookup_matches_five_real_reward_actions_and_counts_food_once():
    data = lookup()
    result = receipt_model.receipt(header(data['trx_info']), data, {'fragment_history': {'data': []}})
    rewards = rewards_data()
    assert result['received'] == EXPECTED == {r['resource_symbol']: r['amount_received'] for r in rewards}
    assert result['costs'] == {'GRAIN': FOOD}
    assert result['gaps'] == []
    assert result['provenance']['received']['VANADIUM'].endswith('split_results[].received_amount')
    assert result['before_tax'] == {r['resource_symbol']: r['claim_amount'] for r in rewards}
    assert result['tax'] == {r['resource_symbol']: r['amount_taxed'] for r in rewards}


def test_regional_multiple_mines_do_not_double_count_parent_or_costs():
    rows = [row(), row()]
    result = harvest.regional_harvest_effects(rows)
    assert result['received'] == {s: v * 2 for s, v in EXPECTED.items()}
    assert result['spent'] == {'GRAIN': FOOD * 2}


@pytest.mark.parametrize('bad', ['missing', 'negative', 'nan', 'duplicate', 'mismatch', 'empty'])
def test_bad_split_stays_unavailable_instead_of_falling_back_to_total_iron(bad):
    data = lookup()
    value = row()
    splits = value['split_results']
    if bad == 'missing': splits[-1].pop('received_amount')
    if bad == 'negative': splits[-1]['received_amount'] = -1
    if bad == 'nan': splits[-1]['received_amount'] = 'NaN'
    if bad == 'duplicate': splits[-1]['resource_symbol'] = 'IRON'
    if bad == 'mismatch': splits[-1]['received_amount'] += 100
    if bad == 'empty': value['split_results'] = []
    data['trx_info']['result'] = {'success': True, 'result': {'success': True, 'data': value}}
    result = receipt_model.receipt(header(data['trx_info']), data)
    assert result['received'] == {}
    assert 'game_amounts_unavailable' in result['gaps']


def test_legacy_unsplit_receipt_still_works():
    value = row()
    value.pop('split_results')
    assert receipt_model.amounts([value])['received'] == {'IRON': TOTAL}


def test_projection_and_region_preview_use_ranges_and_conservative_funding(monkeypatch):
    p = projection(monkeypatch)
    a = harvest.advance(p, datetime(2026, 12, 16, 1, tzinfo=timezone.utc))
    assert a['ore_ranges']['IRON'] == {'min': 50, 'max': 70}
    assert a['ore_ranges']['VANADIUM'] == {'min': 1, 'max': 3}
    summary = {'net_by_token': {}, 'gross_by_token': {}}
    harvest.add_preview_amounts(summary, p, a)
    q = {'net_by_token': {'IRON': 200, 'WOOD': 4}, 'gross_by_token': {'IRON': 200 / .9, 'WOOD': 4 / .9}, 'cost_now': {'GRAIN': 12}}
    result = harvest.split_region_preview(q, summary)
    assert result['ore_ranges']['VANADIUM'] == {'min': 2, 'max': 6}
    assert result['net_by_token']['IRON'] == 100
    assert result['net_by_token']['WOOD'] == 4
    assert result['cost_now'] == {'GRAIN': 12}
    monkeypatch.setenv('CERES_LAND199', '0')
    assert harvest.split_region_preview(q, summary) == q


def test_node_preview_ticks_and_receipt_render_all_five_ores(monkeypatch):
    p = projection(monkeypatch)
    actual = receipt_model.amounts([row()])
    result = run_in_module_context(f"""
const p = {json.dumps(p)};
const a = advanceProjection(p, Date.parse(p.anchor_at));
if (a.ore_ranges.VANADIUM.min !== 1 || a.ore_ranges.IRON.max !== 70) throw Error('range math');
const later = advanceProjection(p, Date.parse(p.anchor_at) + 3600000);
if (later.ore_ranges.VANADIUM.min !== 1.45) throw Error('range ticking');
const preview = singlePlotHarvestLedger({{token:p.token, ...a}});
const receipt = harvestSuccessHtml({{members:[{{outcome:'success', deed_uids:['I-TEST-ORE-1'], region_uid:'PR-BRL-41', received_by_token:{json.dumps(EXPECTED)}, costs_by_token:{json.dumps(actual['costs'])}}}]}});
for (const symbol of {json.dumps(list(EXPECTED))}) {{
 if (!preview.includes(`data-resource="${{symbol}}"`) || !receipt.includes(`data-resource="${{symbol}}"`)) throw Error('missing ' + symbol);
 if (!orePreviewText(a).includes(tokenLabel(symbol))) throw Error('board tooltip missing ' + symbol);
}}
if (!preview.includes('1.00–3.00') || !receipt.includes('{DISPLAY_CHILD}') || receipt.includes('{DISPLAY_PARENT}')) throw Error('wrong amounts');
for (const [min, max, expected] of [[1, 3, '+1.00 to +3.00'], [-3, -1, '−3.00 to −1.00'], [-1, 3, '−1.00 to +3.00']]) {{
  const badge = batchBadgeHtml('VANADIUM', {{min, max}}, 'net');
  if (!badge.includes(`class="hm-batch-number">${{expected}}</span>`)) throw Error('batch range must show a sign for each bound on one line');
  if (badge.includes('is-loss') !== (max < 0)) throw Error('range loss style must match its bounds');
}}
""", entry=ROOT / 'ceres/static/harvest-modal.js')
    assert result.returncode == 0


def test_dec_triggered_harvest_uses_same_actual_split():
    from ceres.routes_dec import _harvest_receipt
    result = _harvest_receipt({'data': {'harvestResults': {'success': True,
        'data': {'success': True, 'results': [row()]}}}}, 'PR-BRL-41')
    member = result['members'][0]
    assert member['outcome'] == 'success'
    assert {s: float(v) for s, v in member['received_by_token'].items()} == EXPECTED
    assert member['costs_by_token'] == {'GRAIN': str(FOOD)}


def test_zero_ore_is_retained():
    value = row()
    child = value['split_results'][-1]
    for field in ('resource_amount', 'received_amount', 'tax_amount'):
        value[field] -= child[field]
        child[field] = 0
    assert receipt_model.amounts([value])['received']['VANADIUM'] == 0


def test_verification_persists_actual_ores_without_reward_or_balance_estimates(monkeypatch, tmp_path):
    import importlib
    from types import SimpleNamespace
    from ceres import routes_harvest as routes, harvest_evidence
    data = lookup()
    info = data['trx_info']
    info['player'] = 'sample01'  # Valid synthetic Hive account for persistence validation.
    body = json.loads(info['data'])
    op = {'lookup_id': info['id'], 'nonce': body['n'], 'success': True,
          'player': info['player'], 'data': body, 'result': json.loads(info['result'])}
    monkeypatch.setattr(importlib.import_module('fides.game_verdict'), 'game_verdict',
                        lambda *a, **k: {'status': 'game_accepted', 'evidence': {'operations': [op]}})
    monkeypatch.setattr(routes, 'record_verification', lambda **k: None)
    monkeypatch.setattr(importlib.import_module('ceres.game_read'), '_get', lambda *a, **k: {'status': 'success', 'data': []})
    member = {'op': body['op'], 'region_uid': body['region_uid'], 'deed_uids': body['deed_uids'], 'nonce': body['n']}
    preview = {'preview_id': 'fixture', 'preview_digest': 'fixture', 'chunks': [{'operations': [], 'members': [member]}]}
    record = harvest_evidence.begin_attempt(tmp_path, info['player'], preview, 0, 'oresfixture')
    harvest_evidence.update_attempt(tmp_path, info['player'], record['attempt_id'], tx_id=info['id'], state='submitted')
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=SimpleNamespace(root=tmp_path))))
    result = routes._verify_harvest_attempt(request, info['player'], {'attempt_id': record['attempt_id']})
    assert result['outcome'] == 'success'
    assert result['members'][0]['received_by_token'] == EXPECTED
    saved = harvest_evidence.load_attempt(tmp_path, info['player'], record['attempt_id'])
    assert saved['members'][0]['received_by_token'] == EXPECTED


def test_node_batch_ranges_wallet_notification_and_affected_plot_refresh():
    from .test_harvest_modal_actions import _source_with_mutable_modal_bindings
    result = run_in_module_context(r"""
M.mode = 'batch'; M.scopeKind = 'all'; M.selectedRegions = new Set(); M.costsOpen = new Set();
M.regionLayout = {resources:['GRAIN','IRON'], rows:[{region_uid:'PR-BRL-41',region_number:'041',plots:1,resources:['GRAIN','IRON']}]};
M.preview = {regions:[{region_uid:'PR-BRL-41',status:'included',net_by_token:{IRON:50,TIN:20,COPPER:5,RHODIUM:3,VANADIUM:1},cost_now:{GRAIN:10.4},
ore_ranges:{IRON:{min:50,max:70},TIN:{min:20,max:35},COPPER:{min:5,max:15},RHODIUM:{min:3,max:10},VANADIUM:{min:1.4,max:3.6}}}],issues:[]};
const html = batchBodyHtml();
for (const symbol of ORE_SYMBOLS) if (!html.includes(`data-resource="${symbol}"`)) throw Error('missing batch ore ' + symbol);
if (!html.includes('class="hm-batch-number">+1 to +4</span>') || !html.includes('Ore ranges are estimates')) throw Error('batch range must use signed whole numbers');
M.costsOpen.add('total');
if (!batchBodyHtml().includes('class="hm-batch-number">−10</span>')) throw Error('batch cost must use whole numbers');
M.player = 'player_owner'; CURRENT_PLAYER = M.player;
const received = {IRON:10,TIN:5,COPPER:3,RHODIUM:2,VANADIUM:1};
const member = {nonce:'one',outcome:'success',game_state:'accepted',evidence:['game_result'],region_uid:'PR-BRL-41',deed_uids:['ore-plot'],received_by_token:received};
let event, refreshed;
balancesChanged = detail => {event=detail;};
refreshHarvestedPlots = members => {refreshed=members;};
const run = {members:[{nonce:'one'}],attemptIds:[]};
applyHarvestVerification(run,{members:[member]},'ores');
if (!ORE_SYMBOLS.every(s=>event.assets.includes(s)) || event.player !== M.player || event.regions[0] !== 'PR-BRL-41') throw Error('wallet invalidation missing');
if (refreshed[0] !== member || run.members[0].received_by_token.VANADIUM !== 1) throw Error('plot/result update missing');
const zero = harvestSuccessHtml({members:[{...member,received_by_token:{...received,VANADIUM:0},costs_by_token:{}}]});
if (!zero.includes('data-resource="VANADIUM"') || !zero.includes('0.00')) throw Error('zero ore hidden');
""", entry=ROOT / 'ceres/static/harvest-modal.js', source=_source_with_mutable_modal_bindings())
    assert result.returncode == 0


def test_already_split_region_quote_keeps_game_amounts(monkeypatch):
    monkeypatch.setenv('CERES_LAND199', '1')
    data = [{'token_symbol': s, 'amount_claimable': n, 'grain_required_for_food': 0,
             'wood_required': 0, 'stone_required': 0, 'iron_required': 0} for s, n in EXPECTED.items()]
    quote = harvest.parse_region_quote({'status': 'success', 'data': data})
    assert quote['net_by_token'] == EXPECTED
    assert harvest.split_region_preview(quote, {}) == quote


def test_preview_missing_pp_uses_full_range_not_zero_pp(monkeypatch):
    p = projection(monkeypatch, None)
    assert p['ore_split']['IRON'] == {'min': 50, 'max': 90}
    assert p['ore_split']['VANADIUM'] == {'min': 0, 'max': 3}


def test_node_region_refresh_invalidates_only_confirmed_plots():
    result = run_in_module_context(r"""
(async () => {
CURRENT_PLAYER = 'sample01';
fetch = async () => ({ok:true,json:async()=>({projection:{state:'idle'},server_now:new Date().toISOString()})});
await refreshPlotHarvest('first', {force:true});
await refreshPlotHarvest('second', {force:true});
if (!plotHarvest('first') || !plotHarvest('second')) throw Error('cache not primed');
refreshHarvestedPlots([{outcome:'success',region_uid:'R-1',deed_uids:[]}],
 [{deed_uid:'first',region:'R-1'},{deed_uid:'second',region:'R-2'}]);
if (plotHarvest('first') || !plotHarvest('second')) throw Error('wrong region cache invalidation');
refreshHarvestedPlots([{outcome:'pending',region_uid:'R-2',deed_uids:['second']}]);
if (!plotHarvest('second')) throw Error('unconfirmed plot invalidated');
})().then(()=>process.exit(0),e=>{console.error(e);process.exit(1);});
""", entry=ROOT / 'ceres/static/harvest-state.js')
    assert result.returncode == 0


def test_live_shape_preview_matches_python_and_browser(monkeypatch):
    monkeypatch.setenv('CERES_LAND199', '1')
    source = preview_data()
    p = harvest.project_harvest_plot(source)
    a = harvest.advance(p, harvest.parse_utc(p['anchor_at']))
    assert p['ore_split']['IRON']['min'] == 50  # Real 101,500 Base PP clamps at 100k.
    assert a['ore_ranges']['VANADIUM']['max'] == pytest.approx(a['net'] * .03)
    result = run_in_module_context(f"""
const p = {json.dumps(p)};
const expected = {json.dumps(a['ore_ranges'])};
const actual = advanceProjection(p, Date.parse(p.anchor_at));
for (const symbol of Object.keys(expected)) for (const edge of ['min','max'])
 if (Math.abs(actual.ore_ranges[symbol][edge]-expected[symbol][edge]) > 1e-8) throw Error('preview parity');
""", entry=ROOT / 'ceres/static/harvest-state.js')
    assert result.returncode == 0
