""": construction rate is a display forecast, never live accrual."""

import copy
import json
from pathlib import Path

import pytest

from ceres.board import project_board
from ceres.harvest import project_harvest_plot
from ceres.worksite_swap import build_swap_targets
from tests.ceres.conftest import build_report, build_details_by_id
from tests.ceres.vm_context import run_in_module_context


def display(row):
    result = run_in_module_context(
        'console.log("IR9734_DISPLAY=" + fmtWorkPerHour(' + json.dumps(row) + '));',
        entry=Path(__file__).parents[2] / 'ceres/static/format.js',
    )
    return result.stdout.split('IR9734_DISPLAY=', 1)[1].strip()


def plot(target='wood', first=False):
    report = build_report()
    source = next(p for p in report['plots'] if p['facts']['resource'] == 'WOOD' and p['staking_facts']['total_construction_pp'] > 0)
    source = copy.deepcopy(source)
    report['plots'] = [source]
    facts, sf, wf = source['facts'], source['staking_facts'], source['worksite_facts']
    facts['is_construction'] = True
    facts['prior_resource'] = None if first else 'WOOD'
    facts['resource'] = None if first else 'WOOD'
    facts['worksite_type'] = None if first else 'Logging Camp'
    wf.update(project_type=f'worksite_{target}_construction', is_construction=True,
              projected_end='2027-01-01T00:00:00Z', hours_to_completion=24,
              is_harvesting=False, rewards_per_hour=0, projected_amount_received=0)
    sf['total_work_per_hour'] = 0
    return report, source


@pytest.mark.parametrize('target,first', [('wood', True), ('research', False)])
def test_target_forecast_uses_board_projection_and_formatter(target, first):
    report, source = plot(target, first)
    row = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    forecast = row['future_work_per_hour']
    assert forecast['resource'] == target
    assert forecast['value'] > 0
    assert row['work_per_hour'] == 0
    assert row['pending_change']['to'] == target
    assert row['pending_change']['hours_to_completion'] == 24
    harvest = project_harvest_plot(source)
    assert harvest['state'] == 'construction'
    assert harvest.get('gross_per_hour') is None
    assert harvest.get('net_at_anchor') is None
    assert harvest['construction']['hours_to_completion'] == 24
    shown = display(row)
    assert target.upper() in shown.upper()
    assert f'{forecast["value"]:,.0f}' in shown or f'{forecast["value"]:,.3f}' in shown
    assert 'future' in shown.lower()
    assert 'harvest' not in row or row['harvest'].get('state') != 'producing'
    # A new capture of the same construction remains the same forecast.
    again = project_board(report, build_details_by_id(), lean=False)['plots'][0]
    assert again['future_work_per_hour'] == forecast
    # Once the game reports completion, live production resumes and the forecast clears.
    source['worksite_facts']['project_type'] = f'worksite_{target}'
    source['facts']['resource'] = target.upper()
    source['staking_facts']['total_work_per_hour'] = forecast['value']
    done = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert done['future_work_per_hour'] is None
    assert done['work_per_hour'] == pytest.approx(forecast['value'])
    assert 'Future ' not in display(done)


def test_unknown_missing_zero_and_ordinary():
    report, source = plot('wood', True)
    sf = source['staking_facts']
    sf['total_construction_pp'] = None
    missing = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert missing['future_work_per_hour']['value'] is None
    assert '—' in display(missing)
    sf['total_construction_pp'] = 0
    zero = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert zero['future_work_per_hour']['value'] == 0
    assert 'Future ' in display(zero) and '>0</span>' in display(zero)
    source['worksite_facts']['project_type'] = 'worksite_unknown_construction'
    unknown = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert unknown['future_work_per_hour']['value'] is None
    source['worksite_facts']['project_type'] = 'worksite_wood'
    ordinary = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert ordinary['future_work_per_hour'] is None
    source['worksite_facts'] = None
    empty = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert empty['future_work_per_hour'] is None
    assert display(empty) == '—'


def test_target_rate_matches_verified_swap_math_and_region_efficiency():
    report, source = plot('research', False)
    sf = source['staking_facts']
    sf['efficiency'] = 0.5
    sf['is_runi_staked'] = False
    row = project_board(report, build_details_by_id(), lean=False)['plots'][0]
    expected_tiles = build_swap_targets(
        terrain=row['terrain'], current_resource='WOOD', status=row['plot_status'],
        total_construction_pp=sf['total_construction_pp'], total_boost=sf['total_boost'],
        deed_status_token_boost=sf['deed_status_token_boost'], total_work_per_hour=0,
        card_abilities_boost=sf['card_abilities_boost'],
        resource_ability_rates=None, efficiency=0.5,
    )
    expected = next(tile['rate']['value'] for tile in expected_tiles if tile['target'] == 'research')
    assert row['future_work_per_hour']['value'] == pytest.approx(expected)
    assert row['future_work_per_hour']['unscaled'] == pytest.approx(expected * 2)
    assert 'Region DEC efficiency' in display(row)


def test_sps_unknown_pool_rate_and_unrelated_construction():
    report, source = plot('sps', False)
    row = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert row['future_work_per_hour'] == {'resource': 'sps', 'value': None, 'unscaled': None}
    assert display(row) == '—'
    source['worksite_facts']['project_type'] = 'building_mill_construction'
    other = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert other['future_work_per_hour'] == {'resource': None, 'value': None, 'unscaled': None}
    assert display(other) == '—'


def test_construction_progress_rate_does_not_replace_future_resource_rate():
    report, source = plot('research', False)
    source['staking_facts']['total_work_per_hour'] = 100
    row = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    assert row['pending_change']['stalled'] is False
    assert row['work_per_hour'] == 100
    assert row['future_work_per_hour']['value'] != 100
    assert 'Research' in display(row)
    assert project_harvest_plot(source)['state'] == 'construction'


def test_planning_view_keeps_its_own_rate_and_tax_case():
    report, _ = plot('wood', True)
    row = project_board(report, build_details_by_id(), lean=True)['plots'][0]
    planned = {**row, 'planning_view': True, 'resource': 'STONE', 'work_per_hour': 12}
    shown = display(planned)
    assert 'Future ' not in shown
    assert 'Stone' in shown
    tax = {**row, 'future_work_per_hour': None, 'resource': 'TAX', 'tax_rate': 0.1, 'work_per_hour': 25}
    assert '10%' in display(tax)
