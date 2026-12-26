"""Real module paths for the  review repairs."""
from tests.ceres.vm_context import run_in_module_context


def test_close_worksite_modal_resets_preview_and_returns_focus():
    body = r"""
BOARD = {plots: [{deed_uid: 'a', building: {level: 5}}]};
let focused = 0;
const reviewOverlay = {dataset: {deedUid: 'a'}, hidden: false};
document.getElementById = (id) => id === 'worksite-modal-overlay' ? reviewOverlay : null;
WORKSITE_MODAL_RETURN_FOCUS = {focus() { focused++; }};
S.WORKSITE_MODAL_PREVIEW = {value: 1};
closeWorksiteModal();
if (!reviewOverlay.hidden || S.WORKSITE_MODAL_PREVIEW !== null || focused !== 1 || WORKSITE_MODAL_RETURN_FOCUS !== null || BUILDING_MODE !== 'place')
  throw Error('close failed to reset preview, building mode, or focus');
closeWorksiteModal();
if (focused !== 1) throw Error('second close focused again');
"""
    result = run_in_module_context(body, check=False)
    assert result.returncode == 0, result.stderr[-2500:]


def test_planning_entry_switch_and_retry_schedule_unmounted_plots():
    body = r"""
(async () => {
  globalThis.Event = class { constructor(type) { this.type = type; } };
  document.body.dataset = {};
  BOARD = {player: 'player0016', generated_at: 'stamp', plots: [
    {deed_uid: 'a', plot: '1'}, {deed_uid: 'b', plot: '2'}, {deed_uid: 'c', plot: '3'}], totals: {}};
  const calls = [];
  fetch = async (url, init) => {
    if (!String(url).includes('/api/board-plans/evaluate')) throw Error('unexpected endpoint ' + url);
    const request = JSON.parse(init.body);
    calls.push(request.rows.map(row => row.deed_uid));
    return {ok: true, status: 200, json: async () => ({generated_at: request.capture_generated_at,
      assets: {}, rows: request.rows.map(row => ({deed_uid: row.deed_uid, coverage: 'complete',
        base_pp: 1, construction_pp: 1, harvest_pp: 1, capacity: {worker_count: 1, card_capacity: 5}}))})};
  };
  const store = boardPlanningStore();
  await store.setPlacement({deed_uid: 'a', group_id: 'worker', slot_index: 0, asset_ref: 'x'});
  await store.setPlacement({deed_uid: 'c', group_id: 'worker', slot_index: 0, asset_ref: 'y'});
  toggleBoardPlanning();
  await new Promise(resolve => setTimeout(resolve, 350));
  if (!calls.flat().includes('a') || !calls.flat().includes('c')) throw Error('entry did not schedule whole board');
  calls.length = 0;
  const originalId = store.selected().id;
  await boardPlanningSetupAction('duplicate');
  await new Promise(resolve => setTimeout(resolve, 350));
  if (!calls.flat().includes('a') || !calls.flat().includes('c')) throw Error('duplicate did not schedule whole board');
  calls.length = 0;
  await boardPlanningSetupAction('select', originalId);
  await new Promise(resolve => setTimeout(resolve, 350));
  if (!calls.flat().includes('a') || !calls.flat().includes('c')) throw Error('setup selection did not schedule whole board');
  calls.length = 0;
  boardPlanningRetry();
  await new Promise(resolve => setTimeout(resolve, 350));
  if (!calls.flat().includes('a') || !calls.flat().includes('c')) throw Error('Retry did not schedule whole board');
  process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
"""
    result = run_in_module_context(body, check=False)
    assert result.returncode == 0, result.stderr[-2500:]


def test_quiet_load_board_schedules_all_planned_rows_before_render():
    body = r"""
(async () => {
  globalThis.Event = class { constructor(type) { this.type = type; } };
  document.body.dataset = {};
  BOARD = {player: 'player0016', generated_at: 'old', plots: [], totals: {}};
  const store = boardPlanningStore();
  await store.setPlacement({deed_uid: 'a', group_id: 'worker', slot_index: 0, asset_ref: 'x'});
  await store.setPlacement({deed_uid: 'c', group_id: 'worker', slot_index: 0, asset_ref: 'y'});
  toggleBoardPlanning();
  const calls = [];
  fetch = async (url, init) => {
    if (String(url).includes('/api/board-plans/evaluate')) {
      const request = JSON.parse(init.body); calls.push(request.rows.map(row => row.deed_uid));
      return {ok: true, status: 200, json: async () => ({generated_at: request.capture_generated_at,
        assets: {}, rows: request.rows.map(row => ({deed_uid: row.deed_uid, coverage: 'complete',
          base_pp: 1, construction_pp: 1, harvest_pp: 1, capacity: {worker_count: 1, card_capacity: 5}}))})};
    }
    if (String(url).startsWith('/api/board')) return {ok: true, status: 200, json: async () => ({
      player: 'player0016', generated_at: 'new', plots: [
        {deed_uid: 'a', plot: '1'}, {deed_uid: 'b', plot: '2'}, {deed_uid: 'c', plot: '3'}], totals: {}})};
    throw Error('unexpected endpoint ' + url);
  };
  await loadBoard({quiet: true, fromCompletedCapture: true});
  await new Promise(resolve => setTimeout(resolve, 350));
  if (!calls.flat().includes('a') || !calls.flat().includes('c') || calls.flat().includes('b'))
    throw Error('loadBoard did not queue the changed rows: ' + JSON.stringify(calls));
  process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
"""
    result = run_in_module_context(body, check=False)
    assert result.returncode == 0, result.stderr[-2500:]


def test_planning_suppresses_live_staged_worksite_in_cell_and_scene():
    body = r"""
document.body.dataset = {};
globalThis.ceresStagedWorksiteBuild = uid => uid === 'a' ? {target: 'stone', targetLabel: 'Quarry'} : null;
const reviewRow = {deed_uid: 'a', resource: 'GRAIN', worksite_type: 'Grain Farm', terrain: 'Plains', pending_change: null};
if (!worksiteCellHtml(reviewRow).includes('Quarry') || sceneResource(reviewRow) !== 'stone')
  throw Error('live staged worksite was not shown');
document.body.dataset.boardMode = 'planning';
if (worksiteCellHtml(reviewRow).includes('Quarry') || sceneResource(reviewRow) !== 'grain')
  throw Error('live staged worksite leaked into planning');
"""
    result = run_in_module_context(body, check=False)
    assert result.returncode == 0, result.stderr[-2500:]
