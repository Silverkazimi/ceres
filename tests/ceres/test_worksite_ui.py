""": real modal, offline board routes, desktop and phone evidence."""
import copy
import json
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


def _choose(select, value):
    """The custom dropdown covers the native select, so set the value the way it does."""
    select.evaluate("(el, value) => { el.value = value; el.dispatchEvent(new Event('change', {bubbles: true})); }", value)


def _wait_for_request(page, requests, wanted):
    for _ in range(100):
        if requests and wanted.items() <= requests[-1].items():
            return
        page.wait_for_timeout(50)
    raise AssertionError((wanted, requests[-3:]))


def _fits(panel):
    assert panel.evaluate('(el) => el.scrollWidth <= el.clientWidth')
    assert panel.locator('.hm-body').evaluate('(el) => el.scrollWidth <= el.clientWidth')
    assert panel.locator('.hm-foot').evaluate('(el) => el.getBoundingClientRect().bottom <= innerHeight')
    assert panel.locator('.worksite-tile[style], .worksite-tile [style]').count() == 0
    text = panel.inner_text()
    for internal in ('MILL.L', 'construction_pp_required', 'cost_per_biome', '[object Object]'):
        assert internal not in text


REFUSED = "document.querySelector('[data-building-preview-note]').textContent.includes('Fixture review refused')"


def _check_choices(page, panel, state, requests, shot):
    """A plot without a building: other worksites as tiles, every level-one building as a card."""
    if state == 'built':
        # A plot with a worksite opens on it; the other structures are one step further.
        current = panel.locator('.ws-manage-worksite [data-worksite-section="current"].is-current')
        assert current.locator('.worksite-tile-badge').inner_text().upper() == 'ON THIS PLOT'
        assert panel.locator('.worksite-tile-option, [data-l199-building]').count() == 0
        panel.locator('button[data-structure-view="switch"]').click()
    options = panel.locator('[data-worksite-section="options"]')
    grid = options.locator('.worksite-tile-grid')
    assert grid.count() == 1
    current = grid.locator('[data-worksite-section="current"].is-current')
    assert current.count() == 1
    if state == 'built':
        assert current.locator('.worksite-tile-badge').inner_text().upper() == 'ON THIS PLOT'
    else:
        assert current.inner_text() == 'No worksite or building'
        assert current.bounding_box()['height'] < grid.locator('.worksite-tile-option').first.bounding_box()['height'] / 2
    assert options.locator('.ws-option-group h4').all_text_contents() == ['Worksites']
    assert options.locator('.ws-catalog-worksites h3.hm-sec-h').all_text_contents() == ['Buildings']
    cards = options.locator('.ws-catalog-grid > .ws-catalog-card')
    assert cards.locator('h3').all_text_contents() == list(BUILDINGS)
    assert cards.locator('.ws-catalog-card-title span').all_text_contents() == ['Level 1'] * len(BUILDINGS)
    assert cards.evaluate_all("""cards => cards.every(card => {
      const box = card.getBoundingClientRect(), art = card.querySelector('.ws-catalog-art img').getBoundingClientRect();
      return art.width > 0 && art.left >= box.left && art.right <= box.right && art.top >= box.top && art.bottom <= box.bottom;
    })""")
    _fits(panel)
    shot('choices')

    page.locator('[data-l199-building="Mill"]').click()
    details = panel.locator('[data-worksite-section="details"]')
    assert details.is_visible()
    assert details.locator('h3').first.text_content() == 'Build Mill · level 1'
    footer = panel.locator('.hm-foot')
    assert footer.locator('[data-building-stage]').inner_text() == 'Stage Build Mill to level 1'
    assert footer.locator('[data-building-preview]').inner_text() == 'Build Mill to level 1'
    _fits(panel)
    shot('details')
    _choose(panel.locator('[data-building-specialization]'), 'LATHEMEAL')
    panel.locator('[data-building-tc]').check()
    footer.locator('[data-building-preview]').click()
    page.wait_for_function(REFUSED)
    assert requests[-1] == {'bldg_type': 'mill', 'target_level': 1, 'time_crystals': 1, 'specialization': 'LATHEMEAL', 'action': 'construct'}
    assert panel.locator('[data-building-sign]').is_disabled()

    def back_to_structures():
        panel.locator('button[data-structure-view="switch"]').click()
        assert panel.locator('[data-worksite-section="details"] [data-building-tc]').count() == 0

    back_to_structures()
    panel.locator('[data-l199-building="Foundry"]').click()
    assert panel.locator('[data-building-specialization]').count() == 0
    back_to_structures()
    panel.locator('[data-l199-building="Blast Furnace"]').click()
    choices = panel.locator('[data-building-specialization] option').all_text_contents()
    assert len(choices) == 8 and 'Granite' in ' '.join(choices), choices
    # Picking a worksite after a building leaves no building selected and no building to sign.
    back_to_structures()
    page.route('**/api/plots/*/worksite-preview*', lambda route: route.fulfill(status=400, json={'detail': 'Fixture review refused'}))
    panel.locator('[data-worksite-action="select-tile"]').first.click()
    assert panel.locator('[data-worksite-action="select-tile"][aria-pressed="true"]').count() == 1
    assert panel.locator('[data-l199-building][aria-pressed="true"]').count() == 0
    assert panel.locator('.hm-foot [data-building-sign]').count() == 0


def _check_building(page, panel, state, requests, shot):
    """A plot with a building: its own facts beside the one next upgrade, then its work orders."""
    current = panel.locator('.ws-manage-layout [data-worksite-section="current"]')
    assert current.locator('h3').inner_text() == 'Mill'
    assert current.locator('.ws-manage-level').inner_text() == 'Level 1'
    assert current.locator('.ws-manage-stats dt').count() == 6
    details = panel.locator('[data-worksite-section="details"]')
    assert details.locator('h3').first.text_content() == 'Upgrade to level 2'
    assert panel.locator('[data-building-preview]').inner_text() == 'Upgrade Mill to level 2'
    assert panel.locator('[data-l199-tile-level]').count() == 0  # levels are built in order: only the next is offered
    assert panel.locator('[data-worksite-section="orders"]').count() == 0
    _fits(panel)
    specialty = panel.locator('[data-building-specialization]')
    offered = [value for value in specialty.locator('option').evaluate_all('els => els.map(el => el.value)') if value]
    assert offered and 'LATHEMEAL' not in offered, offered  # already chosen at level 1
    _choose(specialty, offered[0])
    panel.locator('[data-building-preview]').click()
    page.wait_for_function(REFUSED)
    assert requests[-1] == {'bldg_type': 'mill', 'target_level': 2, 'time_crystals': 0, 'specialization': offered[0], 'action': 'construct'}
    assert panel.locator('[data-building-sign]').is_hidden()

    panel.locator('button[data-structure-view="switch"]').click()
    catalogue = panel.locator('.ws-replacement .ws-catalog-grid').first
    assert catalogue.locator('.ws-catalog-card.is-current h3').all_text_contents() == ['Mill']
    assert catalogue.locator('.ws-catalog-card:not(.is-current) h3').all_text_contents() == [name for name in BUILDINGS if name != 'Mill']
    _fits(panel)
    shot('switch')

    page.evaluate("""async () => {
      const {BOARD} = await import('/static/board.js');
      const {openBuildingOrdersModal} = await import('/static/worksite.js');
      await openBuildingOrdersModal(BOARD.plots[0]);
    }""")
    panel.locator('[data-worksite-section="orders"]').wait_for()
    panel.locator('[data-order-target-net]').uncheck()
    panel.locator('[data-order-qty]').fill('2')
    panel.locator('[data-order-use-tc]').check()
    panel.locator('[data-order-tc]').fill('3')
    _wait_for_request(page, requests, {'symbol': 'LATHEMEAL', 'qty': 2, 'time_crystals': 3, 'action': 'place'})
    assert 'Virtulium' in panel.locator('[data-order-funding]').inner_text()
    page.wait_for_function("document.querySelector('[data-order-cost]').textContent.includes('Fixture review refused')")
    assert panel.locator('[data-order-sign]').is_disabled()
    _fits(panel)
    shot('orders')
    panel.locator('[data-work-order-view="claim"]').click()
    queue = panel.locator('[data-work-order-queue]')
    claim = panel.locator('[data-claim-orders]')
    if state == 'building-orders':
        ready = queue.locator('.hm-order-card.is-ready')
        ready.wait_for()
        # What the player receives, not the 20 the building made before fees.
        assert ready.locator('.hm-order-quantity').inner_text() == '18'
        assert ready.locator('strong').inner_text() == 'Lathemeal'
        claim.click()
        page.wait_for_function(REFUSED)
        assert requests[-1] == {'bldg_mode': 'building', 'action': 'claim'}
    else:
        queue.get_by_text('No work orders on this plot.', exact=True).wait_for()
        assert claim.is_disabled()
    assert panel.locator('[data-order-sign]').is_disabled()


@pytest.mark.parametrize('size', [(1536, 864), (390, 844)], ids=['desktop', 'phone'])
@pytest.mark.parametrize('state', ['empty', 'built', 'magical', 'building', 'building-orders'])
def test_worksite_layout(live_browser, monkeypatch, state, size):
    monkeypatch.setenv('CERES_LAND199', '1')
    browser, base = live_browser
    page = browser.new_page(viewport={'width': size[0], 'height': size[1]})
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def board(route):
        response = route.fetch()
        payload = response.json()
        payload['plots'][0] = scene(payload['plots'][0], state)
        route.fulfill(response=response, body=json.dumps(payload))

    def preview(route):
        requests.append(route.request.post_data_json)
        route.fulfill(status=400, json={'detail': 'Fixture review refused'})

    def shot(name):
        page.screenshot(path=str(OUT / f'{state}-{name}-{size[0]}x{size[1]}.png'))

    page.route('**/api/board*', board)
    sample_orders = [{'work_order_id': 1, 'item_symbol': 'LATHEMEAL', 'total_quantity': 20, 'player_quantity': 18, 'status': 1}] if state == 'building-orders' else []
    page.route('**/api/plots/*/work-orders*', lambda route: route.fulfill(json={'orders': sample_orders}))
    page.route('**/api/plots/*/building-preview*', preview)
    page.goto(f'{base}/?player=sample01')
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
    OUT.mkdir(parents=True, exist_ok=True)
    shot('open')
    (_check_building if state.startswith('building') else _check_choices)(page, panel, state, requests, shot)
    assert not errors, errors
    page.close()


def test_extended_node_regression(monkeypatch, tmp_path):
    import subprocess
    from tests.ceres.test_r2 import staged_preview
    payload = tmp_path / 'preview.json'
    payload.write_text(json.dumps(staged_preview(monkeypatch, True)))
    result = subprocess.run(['node', '--experimental-vm-modules', 'tests/ceres/worksite-ui.mjs', str(payload)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
