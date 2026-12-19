"""Executable regressions for every  runtime finding."""
import copy
import json
import subprocess
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from ceres import routes_op_preview, routes_wallet_lp
from ceres.harvest_routing import Pool, RoutingError
from ceres.op_preview import build_preview
from ceres.worksite_broadcast import build_worksite_preview
from ceres.transaction_identity import app_identity
from fides_land.ops import LandOpError
from tests.ceres.test_op_preview import _report, _plot

ROOT = Path(__file__).parents[2]


def report():
    result = _report()
    plot = _plot('synthetic-deed', workers=2)
    plot['facts'].update(terrain='plains', region='R-1', time_crystal_value=1000)
    result['plots'].append(plot)
    return result


def staged_preview(monkeypatch, enabled, tc=50):
    monkeypatch.setenv('CERES_LAND199', str(int(enabled)))
    monkeypatch.setattr('fides_land.ops._nonce', lambda: 'synthetic-nonce')
    return build_preview(report(), [{'deed_uid':'deed-1', 'group_id':'worker', 'action':'unstake', 'asset_ref':'old-ref'}],
        account='sample', staged_worksites=[{'deed_uid':'synthetic-deed', 'target':'sps', 'time_crystals':tc}])


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('tc', [0, 50])
def test_exact_staged_operation_list_and_tc(monkeypatch, enabled, tc):
    preview = staged_preview(monkeypatch, enabled, tc)
    bodies = [json.loads(op[1]['json']) for op in preview['operations']]
    assert [op[1]['id'] for op in preview['operations']] == ['sm_stake_change'] + (['sm_land_operation'] if enabled else [])
    assert bodies[0]['unstake']['cards'] == [{'card_uid':'CARD-OLD'}]
    assert preview['combined_worksite_deeds'] == (['synthetic-deed'] if enabled else [])
    if enabled:
        assert bodies[1] == {'op':'worksite_sps_construction', 'region_uid':'R-1', 'deed_uids':['synthetic-deed'],
                             'time_crystals':tc, 'app':app_identity(), 'n':'synthetic-nonce'}


def test_browser_renders_buildings_and_checkout_signs_once(monkeypatch, tmp_path):
    preview = staged_preview(monkeypatch, True)
    path = tmp_path / 'preview.json'; path.write_text(json.dumps(preview))
    result = subprocess.run(['node', '--experimental-vm-modules', 'tests/ceres/browser.mjs', str(path)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('status,magic,extra', [('magical','life','virtulium'), ('occupied','','essence'), ('natural','','')])
def test_route_uses_current_ceres_target_list(monkeypatch, enabled, status, magic, extra):
    monkeypatch.setenv('CERES_LAND199', str(int(enabled)))
    r = report(); r['plots'][-1]['facts'].update(status=status, magic_type=magic)
    monkeypatch.setattr(routes_op_preview, '_snapshot', lambda *_: (None,r))
    monkeypatch.setattr(routes_op_preview, 'player_for_request', lambda *_: 'sample')
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=None)))
    allowed={'grain','sps'} | ({extra} if enabled and extra else set()) | ({'research','aura'} if not enabled else set())
    for target in ['grain','wood','research','aura','sps','virtulium','seed','sparkstone','storm','soul','helio','essence']:
        if target in allowed:
            response=routes_op_preview._plot_worksite_preview('synthetic-deed', {'target':target}, request, None)
            assert json.loads(response.body)['target'] == target
        else:
            with pytest.raises(HTTPException) as exc:
                routes_op_preview._plot_worksite_preview('synthetic-deed', {'target':target}, request, None)
            assert exc.value.status_code == 400


@pytest.mark.parametrize('value,cost', [(1000,50),(2000,25),(3000,17)])
def test_worksite_tc_matches_site_overlay(monkeypatch, value, cost):
    monkeypatch.setenv('CERES_LAND199','1')
    r=report();r['plots'][-1]['facts']['time_crystal_value']=value
    p=build_worksite_preview(r,'synthetic-deed','sps',account='sample',time_crystals=cost)
    assert json.loads(p['operations'][0][1]['json'])['time_crystals'] == cost
    with pytest.raises(LandOpError,match='Time Crystal cost'):
        build_worksite_preview(r,'synthetic-deed','sps',account='sample',time_crystals=cost+1)
    monkeypatch.setenv('CERES_LAND199','0')
    assert build_worksite_preview(r,'synthetic-deed','sps',account='sample',time_crystals=50)['time_crystals'] == 50


@pytest.mark.parametrize('kind', ['add','swap_buy'])
@pytest.mark.parametrize('balances', [[],[{'token':'DEC','balance':None}]])
def test_missing_dec_refuses_without_decimal_exception(kind, balances):
    pools={'GRAIN':Pool(1,'GRAIN',Decimal(100),Decimal(100),Decimal(100))}
    body={'kind':kind,'resource_symbol':'GRAIN','region_uid':'R-1','resource_amount':1,'dec_amount':1}
    with pytest.raises(RoutingError, match='DEC balance is unavailable'):
        routes_wallet_lp._build('sample', body, pools, balances, {'status':'success','data':[{'uid':'R-1','grain':10}]})


@pytest.mark.parametrize('target', ['grain','research','sps','aura'])
@pytest.mark.parametrize('tc', [0,50])
def test_legacy_operations_match_head_bytes(monkeypatch, target, tc):
    # Captured by calling HEAD's build_preview, read from local objects without git commands.
    monkeypatch.setenv('CERES_LAND199','0')
    monkeypatch.setattr('fides_land.ops._nonce',lambda:'synthetic-nonce')
    expected=json.loads((ROOT/'tests/fixtures/land/ir9664-legacy-staged-operations.json').read_text())[f'{target}:{tc}']
    # Version identity is deliberately outside this regression's worksite behavior.
    app=json.loads(expected[0][1]['json'])['app']
    actual=build_preview(report(),[{'deed_uid':'deed-1','group_id':'worker','action':'unstake','asset_ref':'old-ref'}],
        account='sample',app=app,staged_worksites=[{'deed_uid':'synthetic-deed','target':target,'time_crystals':tc}])
    assert actual['operations']==expected  # Includes serialized custom_json byte strings.
    assert actual['combined_worksite_deeds']==[]


def test_first_clear_staged_tc_is_preserved_when_enabled(monkeypatch):
    monkeypatch.setenv('CERES_LAND199','1')
    r=report();p=r['plots'][-1];p['diagnostics']=[{'type':'no_worksite'}];p['worksite_facts']={}
    result=build_preview(r,[],account='sample',staged_worksites=[{'deed_uid':'synthetic-deed','target':'grain','time_crystals':1500}])
    assert len(result['operations'])==1
    assert json.loads(result['operations'][0][1]['json'])['time_crystals']==1500
    assert result['combined_worksite_deeds']==['synthetic-deed']


def test_fixture_identity_fields_are_synthetic():
    # The committed rules define the fixture scope; no private audit artifact is needed.
    import re
    rules=json.loads((ROOT/'tests/fixtures/ir9664/identity-rules.json').read_text())
    scanned=[]
    for pattern in rules['fixture_globs']:
        scanned.extend(ROOT.glob(pattern))
    paths=sorted({path for path in scanned if path.is_file() and path.suffix=='.json'})
    assert paths, 'fixture rules must discover at least one committed JSON fixture'
    identity_key=re.compile(rules['identity_key_pattern'], re.I)
    synthetic=re.compile(rules['synthetic_value_pattern'], re.I)
    forbidden=[re.compile(pattern, re.I) for pattern in rules['forbidden_value_patterns']]
    def walk(value, key=''):
        if isinstance(value,dict):
            for k,v in value.items(): walk(v,k)
        elif isinstance(value,list):
            for v in value: walk(v,key)
        elif identity_key.search(key) and isinstance(value,(int,float)):
            assert value < rules['maximum_synthetic_number'], (key,value)
        elif isinstance(value,str) and re.search(r'date|timestamp|_time$|captured_at|recorded_at',key) and re.match(r'20\d\d-\d\d-\d\dT',value):
            assert value.startswith(tuple(rules['synthetic_timestamp_prefixes'])), (key,value)
        elif identity_key.search(key) and isinstance(value,str) and value:
            assert synthetic.search(value), (key,value)
            assert not any(pattern.search(value) for pattern in forbidden), (key,value)
    for path in paths:
        walk(json.loads(path.read_text()))


def test_worksite_tc_cost_missing_is_unavailable_and_tiles_use_same_value(monkeypatch):
    from ceres.worksite_swap import build_swap_targets, worksite_tc_cost
    monkeypatch.setenv('CERES_LAND199','1')
    for value in [None,0,-1,'bad']:
        assert worksite_tc_cost({'time_crystal_value':value}) is None
    tiles=build_swap_targets(terrain='Plains',current_resource='GRAIN',status='natural',
        total_construction_pp=1000,total_boost=0,deed_status_token_boost=0,total_work_per_hour=1,
        time_crystal_value=3000)
    assert next(t for t in tiles if t['target']=='sps')['tc_cost']==17
    r=report();r['plots'][-1]['facts']['time_crystal_value']=None
    with pytest.raises(LandOpError,match='cost is unavailable'):
        build_worksite_preview(r,'synthetic-deed','sps',account='sample',time_crystals=50)
