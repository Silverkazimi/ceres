"""Whole-board planning evaluation uses the saved setup, including rows never mounted."""
from tests.ceres.vm_context import run_in_module_context


def test_scheduler_queues_unmounted_rows_on_edit_and_setup_switch():
    body = r"""
(async () => {
  document.body.dataset = { boardMode: 'planning' };
  BOARD = { player: 'player0014', generated_at: 'stamp', plots: [
    { deed_uid: 'a', plot: '1' }, { deed_uid: 'b', plot: '2' }, { deed_uid: 'c', plot: '3' }], totals: {} };
  const calls = [];
  fetch = async (url, init) => {
    if (!String(url).includes('/api/board-plans/evaluate')) throw Error('detail endpoint was called');
    const request = JSON.parse(init.body); calls.push(request);
    return { ok: true, status: 200, json: async () => ({ generated_at: request.capture_generated_at,
      assets: {}, rows: request.rows.map(row => ({ deed_uid: row.deed_uid, coverage: 'complete',
        base_pp: 1, construction_pp: 1, harvest_pp: 1, capacity: { worker_count: 1, card_capacity: 5 } })) }) };
  };
  const store = boardPlanningStore();
  await store.setPlacement({ deed_uid: 'a', group_id: 'worker', slot_index: 0, asset_ref: 'x' });
  await store.setPlacement({ deed_uid: 'c', group_id: 'worker', slot_index: 0, asset_ref: 'y' });
  boardPlanningEvaluateBoard();
  await new Promise(resolve => setTimeout(resolve, 350));
  const deeds = calls.flatMap(call => call.rows.map(row => row.deed_uid));
  if (!deeds.includes('a') || !deeds.includes('c') || deeds.includes('b')) throw Error(`wrong board queue: ${deeds}`);
  process.exit(0);
})().catch(error => { console.error(error); process.exit(1); });
"""
    result = run_in_module_context(body, check=False)
    assert result.returncode == 0, result.stderr[-3000:]
