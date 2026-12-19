"""Land 1.99 collection shape through the same analysis/projection as the board."""
import copy
import json
from pathlib import Path

import pytest

from ceres.board import project_board
from ceres.land199_buildings import WORKSITE_NAMES as BUILDING_WORKSITE_NAMES
from ceres.resources import worksite_names
from praetoria.land import normalize_plots
from praetoria.land_analysis import LandCapture, analyze_bundle
from praetoria.land_deeds import WORKSITE_NAMES


@pytest.fixture
def bundle(monkeypatch):
    monkeypatch.setenv('CERES_LAND199', '1')
    return json.loads((Path(__file__).parent / 'fixtures/land/deeds-land199-shape.json').read_text())


def project(bundle, lean=False):
    report = analyze_bundle('sample01', bundle, {})
    return report, {r['deed_uid']: r for r in project_board(report, lean=lean)['plots']}


def test_real_shape_joins_by_uid_without_mutation_and_preserves_project_staking(bundle):
    data = bundle['data']
    data['staking_details'][0].update(total_harvest_pp=1234, total_construction_pp=1000,
                                      worker_count=1, is_powered=True, is_power_core_staked=True)
    data['worksite_details'].reverse()
    data['staking_details'].reverse()
    original = copy.deepcopy(bundle)
    report, rows = project(bundle)
    assert bundle == original
    assert rows['SYNTH-DEED-1']['worksite_type'] == 'Grain Farm'
    assert rows['SYNTH-DEED-2']['worksite_type'] == 'Research Hut'
    assert rows['SYNTH-DEED-1']['harvest_pp'] == 1234
    assert rows['SYNTH-DEED-1']['building_targets']
    assert rows['SYNTH-DEED-2']['harvest_pp'] == 0
    for plot in report['plots']:
        uid = plot['deed_uid']
        assert plot['staking_facts'] == next(s for s in data['staking_details'] if s['deed_uid'] == uid)
        assert plot['worksite_facts'] == next(w for w in data['worksite_details'] if w['deed_uid'] == uid)
        assert plot['facts']['deed_stats']['building_in_box'] is True
    assert {p.deed_uid: p.worksite for p in normalize_plots(bundle)} == {
        'SYNTH-DEED-1': 'Grain Farm', 'SYNTH-DEED-2': 'Research Hut'}
    _, lean = project(bundle, lean=True)
    assert lean['SYNTH-DEED-1']['harvest_pp'] == 1234
    assert lean['SYNTH-DEED-1']['worksite_type'] == 'Grain Farm'
    assert lean['SYNTH-DEED-1']['building_targets'] == []  # detail-only projections


@pytest.mark.parametrize('kind,name,pp,targets', [
    ('worksite', 'Grain Farm', 1200, True),
    ('empty', None, 0, True),
    ('magical', 'Sky Nimbus', 1200, True),
    ('castle', 'Castle', 1200, False),
    ('keep', 'Keep', 1200, False),
    ('construction', 'Logging Camp', 0, True),
])
def test_plot_states_on_board(bundle, kind, name, pp, targets):
    data = bundle['data']
    deed, site, stake = (data[key][0] for key in ('deeds', 'worksite_details', 'staking_details'))
    site.pop('worksite_type')  # exercise project_type spelling fallback
    deed.pop('structure_type')
    stake.update(total_harvest_pp=pp, worker_count=int(pp > 0), is_powered=bool(pp))
    if kind == 'empty':
        deed.update(project_type=None, building_type=None)
        data['worksite_details'] = []
    elif kind == 'magical':
        deed.update(project_type='worksite_virtulium', plot_status='magical', magic_type='life')
        site.update(project_type='worksite_virtulium')
    elif kind in ('castle', 'keep'):
        deed.update(project_type=kind + '_operation', plot_status='kingdom', **{kind: True})
        site.update(project_type=kind + '_operation')
    elif kind == 'construction':
        deed.update(project_type='worksite_wood_construction', is_construction=True)
        site.update(project_type='worksite_wood_construction', is_construction=True)
    report, rows = project(bundle)
    row = rows['SYNTH-DEED-1']
    assert row['worksite_type'] == name
    assert row['harvest_pp'] == pp
    assert bool(row['building_targets']) is targets
    if kind == 'construction':
        assert row['is_construction'] is True
        assert 'construction_incomplete' in {d['type'] for d in report['plots'][0]['diagnostics']}


@pytest.mark.parametrize('key,name', WORKSITE_NAMES.items())
def test_every_project_spelling_including_magical_matches_existing_registry(bundle, key, name):
    assert BUILDING_WORKSITE_NAMES == WORKSITE_NAMES == worksite_names()
    deed = bundle['data']['deeds'][0]
    deed.update(project_type='worksite_' + key, structure_type='')
    bundle['data']['worksite_details'] = []
    report, _ = project(bundle)
    assert report['plots'][0]['facts']['worksite_type'] == name


def test_legacy_name_and_level_win_and_unknown_project_stays_unknown(bundle):
    deed = bundle['data']['deeds'][0]
    deed.update(worksite_type='Quarry', project_type='worksite_grain', building_level=3, structure_level=2)
    report, rows = project(bundle)
    assert rows['SYNTH-DEED-1']['worksite_type'] == 'Quarry'
    assert report['plots'][0]['facts']['building_level'] == 3
    deed.pop('worksite_type')
    deed.update(project_type='worksite_unknown', structure_type='Unknown')
    bundle['data']['worksite_details'] = []
    assert project(bundle)[1]['SYNTH-DEED-1']['worksite_type'] is None


def test_building_details_join_and_survive_single_deed_subset(bundle):
    data = bundle['data']
    deed = data['deeds'][0]
    deed.update(project_type='building_mill', structure_type='Mill')
    deed.pop('is_construction')
    data['worksite_details'] = []
    data['building_details'] = [
        {'deed_uid': 'SYNTH-DEED-2', 'building_type': 'foundry', 'level': 5},
        {'deed_uid': 'SYNTH-DEED-1', 'building_type': 'mill', 'level': 2, 'is_construction': False},
    ]
    narrowed = LandCapture._bundle_for_deeds(bundle, {'SYNTH-DEED-1'})
    assert len(narrowed['data']['building_details']) == 1
    report, rows = project(narrowed)
    facts = report['plots'][0]['facts']
    assert facts['building_type'] == 'mill'
    assert facts['building_level'] == 2
    assert facts['is_construction'] is False
    assert facts['project_type'] == 'building_mill'
    assert rows['SYNTH-DEED-1']['building']['name'] == 'Mill'
    assert rows['SYNTH-DEED-1']['building']['level'] == 2
    assert rows['SYNTH-DEED-1']['building_targets']


def test_optional_building_array_and_legacy_empty_worksite_are_preserved(bundle):
    bundle['data']['building_details'] = None
    deed = bundle['data']['deeds'][0]
    deed.update(worksite_type='', structure_level=2)
    report, rows = project(bundle)
    assert rows['SYNTH-DEED-1']['worksite_type'] == ''
    assert report['plots'][0]['facts']['building_level'] == 2


def test_detail_only_identity_and_construction_fallback(bundle):
    deed = bundle['data']['deeds'][0]
    for key in ('project_type', 'is_construction', 'structure_type'):
        deed.pop(key)
    site = bundle['data']['worksite_details'][0]
    site.update(project_type='worksite_wood_construction', worksite_type='Logging Camp', is_construction=True)
    facts = project(bundle)[0]['plots'][0]['facts']
    assert facts['project_type'] == 'worksite_wood_construction'
    assert facts['worksite_type'] == 'Logging Camp'
    assert facts['is_construction'] is True
