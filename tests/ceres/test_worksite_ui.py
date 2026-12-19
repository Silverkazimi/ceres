""": real modal, offline board routes, desktop and phone evidence."""
import copy
import json
import os
from pathlib import Path

import pytest
from ceres.land199_buildings import BUILDINGS, building_projection
from ceres.worksite_swap import build_swap_targets
from tests.ceres.conftest import spawn_live_ceres
from tests.ceres.test_land199_2 import _workers

pytestmark = pytest.mark.browser

OUT = Path(__file__).parents[2] / 'ci-captures/ui'

@pytest.fixture(scope='module')
def live_browser():
    with spawn_live_ceres() as value:
        yield value


def scene(row, state):
    row = copy.deepcopy(row)
    row.update(terrain='Plains', assets_loaded=True, worksite_completion=None,
               is_construction=False, pending_change=None, worksite_tc_cost=50,
               swap_eligibility={'eligible': True}, worksite_type='Grain Farm' if state == 'built' else '')
    row['building_targets'] = [building_projection(name, level, 'Plains', _workers(10))
                               for name in BUILDINGS for level in range(1, 6)]
    row['building'] = None
    row['swap_targets'] = build_swap_targets(terrain='Plains', current_resource='GRAIN' if state == 'built' else None,
        status='magical' if state == 'magical' else 'natural', magic_type='life',
        total_construction_pp=10000, total_boost=0, deed_status_token_boost=0,
        total_work_per_hour=200 if state == 'built' else 0, base_pp=10000, time_crystal_value=1000)
    if state.startswith('building'):
        row['building'] = building_projection('Mill', 1, 'Plains', _workers(10))
        row['building']['specializations'] = ['LATHEMEAL']
        row['worksite_type'] = 'Mill'
        row['swap_targets'] = []
    if state == 'empty':
        row['swap_targets'] = [{**t, 'first_clear': True, 'clear_pp_required': 1500000, 'time_hours': 150}
                               for t in row['swap_targets']]
    return row


@pytest.mark.parametrize('size', [(1536, 864), (390, 844)], ids=['desktop', 'phone'])
@pytest.mark.parametrize('state', ['empty', 'built', 'magical', 'building', 'building-orders'])
def test_worksite_layout(live_browser, monkeypatch, state, size):
    monkeypatch.setenv('CERES_LAND199', '1')
    browser, base = live_browser
    page = browser.new_page(viewport={'width': size[0], 'height': size[1]})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    def board(route):
        response = route.fetch()
        payload = response.json()
        payload['plots'][0] = scene(payload['plots'][0], state)
        route.fulfill(response=response, body=json.dumps(payload))
    phase = os.environ.get('IR9670_CAPTURE', 'after')
    if phase == 'before':
        def baseline_source(route):
            from urllib.parse import urlsplit
            name = Path(urlsplit(route.request.url).path).name
            route.fulfill(path=str(OUT / 'baseline' / name), content_type='text/css' if name.endswith('.css') else 'text/javascript')
        for name in ('worksite.js', 'building-preview.js', 'ceres.css'):
            page.route(f'**/static/{name}*', baseline_source)
    page.route('**/api/board*', board)
    sample_orders = [{'item_symbol': 'LATHEMEAL', 'total_quantity': 20, 'player_quantity': 18, 'status': 1}] if state == 'building-orders' else []
    page.route('**/api/plots/*/work-orders*', lambda route: route.fulfill(json={'orders': sample_orders}))
    page.goto(base)
    page.wait_for_function("async () => (await import('/static/board.js')).BOARD?.plots?.length > 0")
    page.evaluate("""async () => {
      const {BOARD} = await import('/static/board.js');
      const {openWorksiteModal} = await import('/static/worksite.js');
      await openWorksiteModal(BOARD.plots[0]);
    }""")
    panel = page.locator('#worksite-modal-overlay')
    panel.wait_for(state='visible')
    page.evaluate('document.fonts.ready')
    page.wait_for_function("Array.from(document.querySelectorAll('#worksite-modal-overlay img')).every(img => img.complete)")
    phase = os.environ.get('IR9670_CAPTURE', 'after')
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f'{phase}-{state}-{size[0]}x{size[1]}.png'))
    if phase != 'before':
        assert panel.locator('[data-worksite-section="current"]').count() == 1
        headings = panel.locator('[data-worksite-section="options"] .ws-option-group h4').all_text_contents()
        assert headings == (['Buildings'] if state.startswith('building') else ['Worksites', 'Buildings'])
        assert panel.locator('.l199-building-choice:not(.worksite-tile)').count() == 0
        assert panel.evaluate('(el) => el.scrollWidth <= el.clientWidth')
        assert panel.locator('.hm-body').evaluate('(el) => el.scrollWidth <= el.clientWidth')
        assert panel.locator('.hm-foot').evaluate('(el) => el.getBoundingClientRect().bottom <= innerHeight')
        assert panel.locator('[data-l199-level]').count() == 0
        assert panel.locator('[data-l199-set]').count() == 0
        if size[0] == 1536:
            assert panel.locator('.worksite-panel').bounding_box()['width'] >= 1490
        art = panel.locator('.ws-building-art').first
        assert art.locator('img').bounding_box()['width'] >= art.bounding_box()['width'] * .95
        assert panel.locator('.l199-building-choice .worksite-tile-rate').filter(has_text='PP/hour').count() == 0
        if state.startswith('building'):
            assert panel.locator('[data-l199-tile-level="2"]').get_attribute('aria-pressed') == 'true'
            assert panel.locator('[data-building-preview]').inner_text() == 'Upgrade Mill to level 2'
            assert panel.locator('[data-worksite-section="orders"]').count() == 0
        else:
            page.locator('[data-l199-building="Mill"]').click()
            assert page.locator('[data-worksite-section="details"]').is_visible()
            assert page.locator('.hm-foot [data-building-preview]').is_visible()
            page.locator('[data-worksite-section="details"]').scroll_into_view_if_needed()
            page.screenshot(path=str(OUT / f'{phase}-{state}-details-{size[0]}x{size[1]}.png'))
        assert panel.locator('.hm-body').evaluate('(el) => el.scrollWidth <= el.clientWidth')
        text = panel.inner_text()
        for internal in ('MILL.L', 'construction_pp_required', 'cost_per_biome', '[object Object]'):
            assert internal not in text
        assert panel.locator('.worksite-tile[style], .worksite-tile [style]').count() == 0
        requests = []
        def preview(route):
            requests.append(route.request.post_data_json)
            route.fulfill(status=400, json={'detail': 'Fixture review refused'})
        page.route('**/api/plots/*/building-preview*', preview)
        if state.startswith('building'):
            for level in (3, 4, 5, 2):
                panel.locator(f'[data-l199-tile-level="{level}"]').click()
                assert panel.locator('[data-worksite-section="details"] h3').inner_text() == f'MILL · TARGET LEVEL {level}'
                assert panel.locator('[data-building-preview]').inner_text() == f'Upgrade Mill to level {level}'
                assert panel.locator('[data-building-preview]').is_disabled() == (level != 2)
                assert panel.locator('[data-l199-building][aria-pressed="true"]').count() == 1
            panel.locator('[data-building-specialization]').select_option('LATHEMEAL')
            panel.locator('[data-building-preview]').click()
            page.wait_for_function("document.querySelector('[data-building-preview-note]').textContent.includes('Fixture review refused')")
            assert requests[-1] == {'bldg_type': 'mill', 'target_level': 2, 'time_crystals': 0, 'specialization': 'LATHEMEAL', 'action': 'construct'}
            page.evaluate("""async () => {
              const {BOARD} = await import('/static/board.js');
              const {openBuildingOrdersModal} = await import('/static/worksite.js');
              await openBuildingOrdersModal(BOARD.plots[0]);
            }""")
            panel.locator('[data-worksite-section="orders"]').wait_for()
            page.screenshot(path=str(OUT / f'{phase}-{state}-section-orders-{size[0]}x{size[1]}.png'))
            panel.locator('[data-order-qty]').fill('2')
            panel.locator('[data-order-tc]').fill('3')
            assert 'Virtulium' in panel.locator('[data-order-cost]').inner_text()
            assert panel.locator('[data-order-preview]').count() == 0
            panel.locator('[data-order-sign]').click()
            page.wait_for_function("document.querySelector('[data-building-preview-note]').textContent.includes('Fixture review refused')")
            assert requests[-1] == {'symbol': 'LATHEMEAL', 'qty': 2, 'time_crystals': 3, 'action': 'place'}
            panel.locator('[data-work-order-view="claim"]').click()
            queue_text = '20 Lathemeal' if state == 'building-orders' else 'No work orders on this plot.'
            panel.locator('[data-work-order-queue]').get_by_text(queue_text, exact=True).wait_for()
            panel.locator('[data-claim-orders]').click()
            page.wait_for_function("document.querySelector('[data-building-preview-note]').textContent.includes('Fixture review refused')")
            assert requests[-1] == {'bldg_mode': 'building', 'action': 'claim'}
            assert panel.locator('[data-order-sign]').is_disabled()
        else:
            panel.locator('[data-building-specialization]').select_option('LATHEMEAL')
            panel.locator('[data-building-tc]').check()
            panel.locator('[data-building-preview]').click()
            page.wait_for_function("document.querySelector('[data-building-preview-note]').textContent.includes('Fixture review refused')")
            assert requests[-1] == {'bldg_type': 'mill', 'target_level': 1, 'time_crystals': 1, 'specialization': 'LATHEMEAL', 'action': 'construct'}
            assert panel.locator('[data-building-sign]').is_disabled()
            panel.locator('[data-l199-building="Foundry"]').click()
            assert panel.locator('[data-building-specialization]').count() == 0
            panel.locator('[data-l199-building="Blast Furnace"]').click()
            assert panel.locator('[data-building-specialization] option').count() == 8
            assert 'Granite' in panel.locator('[data-building-specialization]').inner_text()
            # Switching families leaves exactly one selected option and the matching footer.
            page.route('**/api/plots/*/worksite-preview*', lambda route: route.fulfill(status=400, json={'detail': 'Fixture review refused'}))
            panel.locator('[data-worksite-action="select-tile"]').first.click()
            assert panel.locator('[data-l199-building][aria-pressed="true"]').count() == 0
            assert panel.locator('.hm-foot [data-building-sign]').count() == 0
        assert not errors, errors
    page.close()


def test_extended_node_regression(monkeypatch, tmp_path):
    import subprocess
    from tests.ceres.test_r2 import staged_preview
    payload = tmp_path / 'preview.json'
    payload.write_text(json.dumps(staged_preview(monkeypatch, True)))
    result = subprocess.run(['node', '--experimental-vm-modules', 'tests/ceres/worksite-ui.mjs', str(payload)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
