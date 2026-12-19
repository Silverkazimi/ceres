""": actual Worksite dropdown and filtered fixture rows in Chromium."""
import copy
import json
import subprocess
from pathlib import Path

import pytest
from ceres.resources import RESOURCES
from tests.ceres.conftest import spawn_live_ceres

OUT = Path(__file__).resolve().parents[2] / 'ci-captures'
BUILDINGS = ['Arcane Dispensary', 'Artifice Assembly', 'Aura Lab', 'Sawmill',
             'Blast Furnace', 'Runology Tower', 'Foundry', 'Mill']


def test_filter_node():
    subprocess.run(['node', 'tests/ceres/filter.mjs'], check=True)


@pytest.mark.parametrize('enabled', [True, False])
def test_worksite_filter_browser(monkeypatch, enabled):
    monkeypatch.setenv('CERES_LAND199', '1' if enabled else '0')
    monkeypatch.setenv('CERES_TEST_ISOLATED_SERVER', '1')
    with spawn_live_ceres() as (browser, base):
        page = browser.new_page(viewport={'width': 1536, 'height': 864})
        expected = []
        def board(route):
            response = route.fetch()
            payload = response.json()
            original = payload['plots'][0]
            rows = []
            expected.clear()
            for resource in RESOURCES:
                if not resource.worksite_name or (not enabled and resource.kind == 'magical'):
                    continue
                row = copy.deepcopy(original)
                row.update(resource=resource.symbol, worksite_type=resource.worksite_name,
                           building=None, planned_building=None)
                rows.append(row)
                expected.append((resource.symbol, resource.worksite_name))
            if enabled:
                for name in BUILDINGS:
                    if name == 'Aura Lab':
                        continue
                    row = copy.deepcopy(original)
                    row.update(resource='GRAIN', worksite_type=name, building={'name': name}, planned_building=None)
                    rows.append(row)
                    expected.append((name, name))
            for index, row in enumerate(rows):
                row.update(plot=f'901-01-{index + 1:03}', deed_uid=f'fixture-worksite-{index}')
            payload['plots'] = rows
            route.fulfill(response=response, body=json.dumps(payload))
        page.route('**/api/board*', board)
        page.goto(base)
        page.wait_for_function("document.querySelectorAll('#plot-tbody > tr.plot-row').length > 0")
        options = page.locator('#resource-filter option').evaluate_all('(els)=>els.map(e=>({value:e.value,label:e.textContent}))')
        assert [(o['value'], o['label']) for o in options if o['value']] == expected
        type_labels = page.locator('#status-filter option').all_text_contents()
        assert not set(type_labels) & {name for _, name in expected}
        trigger = page.locator('#resource-filter').locator('..').locator('.csel-trigger')
        assert trigger.get_attribute('aria-label') == 'Worksite filter'
        trigger.click()
        OUT.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT / f'filter-{enabled}.png'))
        trigger.click()
        for value, name in expected:
            # Select through the real custom control, preserving its change/render path.
            trigger.click()
            page.locator('#resource-filter').locator('..').locator(f'.csel-option[data-value="{value}"]').click()
            trigger.click()
            page.wait_for_function("document.querySelectorAll('#plot-tbody > tr.plot-row').length === 1")
            selected = page.evaluate("async () => { const {BOARD,matchesFilters}=await import('/static/board.js'); return BOARD.plots.filter(matchesFilters).map(r=>r.worksite_type); }")
            assert selected == [name]
            page.locator('#resource-filter').evaluate("el=>{for(const o of el.options)o.selected=false;el.dispatchEvent(new Event('change',{bubbles:true}));}")
        (OUT / f'filter-{enabled}.json').write_text(json.dumps(options, indent=2))
        page.close()
