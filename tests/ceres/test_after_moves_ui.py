""": a limit-parked construction resumes only after its linked moves confirm."""

from tests.ceres.vm_context import run_in_module_context


def test_limit_parked_construction_resumes_after_last_governing_move():
    result = run_in_module_context(r"""
(async () => {
  BOARD = { player: 'player0006', generated_at: 'capture-a', plots: [] };
  S.CERES_CHECKOUT_OPEN = true;
  document.createElement = () => ({ style: {}, setAttribute() {}, addEventListener() {}, replaceChildren() {}, append() {},
    classList: { add() {}, remove() {}, toggle() {} } });
  const first = { deed_uid: 'A', group_id: 'worker', action: 'unstake', asset_ref: 'card-a' };
  const second = { deed_uid: 'B', group_id: 'worker', action: 'unstake', asset_ref: 'card-b' };
  CERES_STAGE.push(first, second);
  const build = { target: 'essence', timeCrystals: 0 };
  CERES_STAGED_WORKSITES.set('B', build);
  const other = { target: 'grain', parkedReason: 'Waiting for worker details' };
  CERES_STAGED_WORKSITES.set('C', other);
  fetch = async () => ({ ok: true, status: 200, json: async () => ({
    account: 'player0006', chunks: [], excluded_moves: [], combined_worksite_deeds: [],
    parked_worksites: [{ deed_uid: 'B', reason: 'Sign the moves first; construction follows once the moves are confirmed.',
      reason_kind: 'after-moves', governing_move_indexes: [0, 1] },
      { deed_uid: 'C', reason: 'Waiting for worker details' }],
  }) });
  await requestOperationPreview({ scope: 'portfolio' });
  const review = CERES_PREVIEWS.get(CERES_PORTFOLIO_KEY);
  if (build.parkedReasonKind !== 'after-moves' || build.governingMoves.length !== 2) throw Error('component tracking missing');
  if (!worksiteBuildHtml('B', build).includes('ch-status is-waiting')) throw Error('parked construction shown ready');
  const chunk = (deedUid, ref) => ({ operations: [["custom_json", { json: JSON.stringify({
    deed_uid: deedUid, unstake: { cards: [ref] },
  }) }]] });
  clearConfirmedChunkEntries(review, chunk('A', 'card-a'));
  if (!build.parkedReason || build.parkedReasonKind !== 'after-moves') throw Error('pending component move unparked build');
  if (CERES_STAGE.length !== 1 || CERES_STAGE[0] !== second) throw Error('wrong move cleared');
  clearConfirmedChunkEntries(review, chunk('B', 'card-b'));
  if (build.parkedReason || build.parkedReasonKind || build.governingMoves) throw Error('confirmed component left construction parked');
  if (!worksiteBuildHtml('B', build).includes('ch-status is-ok')) throw Error('construction did not become signable');
  if (other.parkedReason !== 'Waiting for worker details') throw Error('unrelated park reason cleared');
  if (CERES_PREVIEWS.has(CERES_PORTFOLIO_KEY)) throw Error('stale preview retained');
  if (!hasStagedWorksiteBuilds() || !CERES_STAGED_WORKSITES.has('B')) throw Error('construction left the normal signing path');
  console.log('ok');
})().catch(error => { console.error(error); process.exitCode = 1; });
""")
    assert "ok" in result.stdout
