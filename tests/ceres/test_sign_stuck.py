""": preview refusals settle, and one worksite cannot veto another plot."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from ceres import routes_op_preview
from ceres.op_preview import build_preview
from tests.ceres.test_op_preview import _plot, _report
from tests.ceres.vm_context import run_in_module_context


def _existing_plot(uid, *, powered):
    plot = _plot(uid, powered=powered, workers=1)
    plot["facts"].update({"terrain": "plains", "region": "PR-TST-1", "status": "occupied", "magic_type": "neutral"})
    return plot


def test_refused_existing_worksite_is_parked_while_other_plot_prepares():
    report = _report()
    report["plots"].append(_existing_plot("powerless", powered=False))
    moves = [{"deed_uid": "deed-1", "group_id": "worker", "action": "unstake", "asset_ref": "old-ref"}]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        result = build_preview(report, moves, account="player0006", staged_worksites=[{"deed_uid": "powerless", "target": "essence"}])
    assert result["chunk_count"] == 1
    assert result["combined_worksite_deeds"] == []
    assert result["parked_worksites"][0]["deed_uid"] == "powerless"
    assert "no power source" in result["parked_worksites"][0]["reason"]
    assert "unstake" in json.loads(result["chunks"][0]["operations"][0][1]["json"])


def test_staged_power_makes_existing_worksite_signable_in_same_batch():
    report = _report()
    report["plots"].append(_existing_plot("powerless", powered=False))
    report["unassigned_items"]["power_core"] = {"uids": ["staged-core"]}
    moves = [{"deed_uid": "powerless", "group_id": "power_core", "action": "stake", "asset_ref": "staged-core"}]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        result = build_preview(report, moves, account="player0006", staged_worksites=[{"deed_uid": "powerless", "target": "essence"}])
    assert result["parked_worksites"] == []
    assert result["combined_worksite_deeds"] == ["powerless"]
    assert result["chunk_count"] == 1
    ops = [json.loads(op[1]["json"]) for chunk in result["chunks"] for op in chunk["operations"]]
    assert len(ops) == 2
    assert "stake" in ops[0]
    assert ops[1].get("op") == "worksite_essence_construction"


def test_oversized_first_clear_parks_its_plot_and_keeps_other_plot():
    report = _report()
    first = _plot("first", powered=False, workers=0)
    first["facts"].update({"terrain": "plains", "region": "PR-1", "plot": "39-1-2"})
    first["facts"].pop("worksite_type")
    first.pop("worksite_facts")
    first["diagnostics"] = [{"type": "no_worksite"}]
    report["plots"].append(first)
    report["unassigned_items"]["power_core"] = {"uids": ["staged-core"]}
    moves = [
        {"deed_uid": "first", "group_id": "power_core", "action": "stake", "asset_ref": "staged-core"},
        {"deed_uid": "first", "group_id": "worker", "action": "stake", "asset_ref": "new-ref", "slot_index": 0},
        {"deed_uid": "deed-1", "group_id": "worker", "action": "unstake", "asset_ref": "old-ref"},
    ]
    result = build_preview(report, moves, account="player0006", max_ops_per_tx=2,
                           staged_worksites=[{"deed_uid": "first", "target": "grain"}])
    assert result["chunk_count"] == 1
    assert result["parked_worksites"][0]["deed_uid"] == "first"
    assert "do not fit" in result["parked_worksites"][0]["reason"]
    assert "039-01-002" in result["parked_worksites"][0]["reason"]
    assert "for first" not in result["parked_worksites"][0]["reason"]
    assert {move["asset_ref"] for move in result["excluded_moves"]} == {"staged-core", "new-ref"}
    assert "unstake" in json.loads(result["chunks"][0]["operations"][0][1]["json"])


def test_http_400_settles_preview_without_repeat_and_shows_reason():
    result = run_in_module_context(r"""
(async () => {
  BOARD = { player: 'player0006', generated_at: '2026-12-16T00:00:00Z', plots: [] };
  S.CERES_CHECKOUT_OPEN = true;
  CERES_STAGE.push({ deed_uid: 'deed-1', group_id: 'worker', action: 'unstake', asset_ref: 'old-ref' });
  CERES_STAGED_WORKSITES.set('powerless', { target: 'essence', timeCrystals: 10 });
  let calls = 0;
  const clock = [];
  setTimeout = fn => { clock.push(fn); return clock.length; };
  fetch = async () => {
    calls++;
    return { ok: false, status: 400, json: async () => ({ detail: 'This plot has no power source' }) };
  };
  await requestOperationPreview({ scope: 'portfolio' });
  const review = CERES_PREVIEWS.get(CERES_PORTFOLIO_KEY);
  if (review.loading || !review.error?.includes('no power source')) throw Error('400 must settle with refusal');
  const signature = JSON.stringify({
    moves: checkoutSignableEntries().map(stageMovePayload),
    stagedWorksites: [...CERES_STAGED_WORKSITES.entries()].map(([deedUid, build]) => ({ deed_uid: deedUid, target: build.target, time_crystals: build.timeCrystals || 0 })),
  });
  if (checkoutPreviewNeedsRefresh(review, signature)) throw Error('same staged batch requested again');
  for (const tick of clock.splice(0)) tick();
  await Promise.resolve();
  if (calls !== 1) throw Error(`expected one fetch, got ${calls}`);
  const html = worksiteBuildHtml('powerless', { target: 'essence', parkedReason: 'This plot has no power source' });
  if (!html.includes('no power source') || !html.includes('data-checkout-action="undo-worksite"')) throw Error('plot refusal or Undo missing');
  console.log('ok');
})().catch(error => { console.error(error); process.exitCode = 1; });
""")
    assert "ok" in result.stdout


def test_pending_worker_detail_parks_only_its_plot_and_retries_with_a_fresh_live_read(monkeypatch):
    report = _report()
    report["plots"][0]["asset_fetch"] = {"worker_detail_pending": ["old-ref"]}
    report["plots"].append(_plot("ready", workers=0))
    fresh = _report()
    fresh["plots"].append(_plot("ready", workers=0))
    reads = iter((report, fresh))
    touched_reads = []
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda request, player: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda request, account: (object(), report))
    monkeypatch.setattr(routes_op_preview.capture_mod, "load_card_pool", lambda value: value)
    def live(config, account, touched, stored):
        touched_reads.append(touched)
        return {"report": next(reads), "failed": []}
    monkeypatch.setattr(routes_op_preview.capture_mod, "read_plots_live", live)
    monkeypatch.setattr(routes_op_preview, "build_preview", lambda _report, moves, **kwargs: {
        "chunks": [{"operations": []}], "excluded_moves": [], "parked_worksites": [],
        "seen_moves": moves, "seen_worksites": kwargs["staged_worksites"],
    })
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    body = {"moves": [{"deed_uid": "deed-1", "action": "unstake", "asset_ref": "old-ref"},
                      {"deed_uid": "ready", "action": "unstake", "asset_ref": "other-ref"}],
            "staged_worksites": [{"deed_uid": "deed-1", "target": "grain"}]}
    waiting = routes_op_preview._preview(None, body, request, None)
    assert waiting["waiting_plot_deeds"] == ["deed-1"]
    assert [move["deed_uid"] for move in waiting["seen_moves"]] == ["ready"]
    assert waiting["excluded_moves"][0]["index"] == 0
    assert waiting["parked_worksites"][0]["deed_uid"] == "deed-1"
    ready = routes_op_preview._preview(None, {"moves": body["moves"][:1],
                                              "staged_worksites": body["staged_worksites"]}, request, None)
    assert ready["waiting_plot_deeds"] == []
    assert touched_reads == [["deed-1", "ready"], ["deed-1"]]


def test_cross_plot_move_into_parked_first_clear_excludes_both_intents():
    report = _report()
    first = _plot("first", powered=False, workers=0)
    first["facts"].update({"terrain": "plains", "region": "PR-1"})
    first["facts"].pop("worksite_type")
    first.pop("worksite_facts")
    first["diagnostics"] = [{"type": "no_worksite"}]
    report["plots"].append(first)
    report["unassigned_items"]["power_core"] = {"uids": ["staged-core", "other-core"]}
    report["bonus_assets"] = [{"asset_ref": "runi-ref", "uid": "CARD-RUNI",
                               "stake_type_uid": "STK-LND-RUNI", "stake_ref_uid": "deed-1"}]
    moves = [
        {"deed_uid": "first", "group_id": "runi", "action": "stake", "asset_ref": "runi-ref"},
        {"deed_uid": "first", "group_id": "power_core", "action": "stake", "asset_ref": "staged-core"},
        {"deed_uid": "deed-1", "group_id": "power_core", "action": "stake", "asset_ref": "other-core"},
    ]
    result = build_preview(report, moves, account="player0006", max_ops_per_tx=2,
                           staged_worksites=[{"deed_uid": "first", "target": "grain"}])
    assert [entry["index"] for entry in result["excluded_moves"]] == [0, 1]
    assert result["chunk_count"] == 1
    ops = [json.loads(op[1]["json"]) for chunk in result["chunks"] for op in chunk["operations"]]
    assert all(op.get("deed_uid") != "first" for op in ops)
    assert all("CARD-RUNI" not in json.dumps(op) for op in ops)


def test_existing_worksite_power_dependency_is_atomic_or_parked():
    report = _report()
    report["plots"].append(_existing_plot("powerless", powered=False))
    report["unassigned_items"]["power_core"] = {"uids": ["staged-core"]}
    moves = [{"deed_uid": "powerless", "group_id": "power_core", "action": "stake", "asset_ref": "staged-core"}]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        joined = build_preview(report, moves, account="player0006", staged_worksites=[{"deed_uid": "powerless", "target": "essence"}])
        parked = build_preview(report, moves, account="player0006", max_ops_per_tx=1,
                               staged_worksites=[{"deed_uid": "powerless", "target": "essence"}])
    assert joined["chunk_count"] == 1 and joined["chunks"][0]["op_count"] == 2
    assert parked["combined_worksite_deeds"] == []
    assert parked["parked_worksites"][0]["deed_uid"] == "powerless"
    assert parked["chunk_count"] == 1 and parked["chunks"][0]["op_count"] == 1


def test_removing_staged_power_parks_existing_worksite_without_uid_in_reason():
    report = _report()
    report["plots"][0] = _existing_plot("deed-1", powered=True)
    report["bonus_assets"] = [{"asset_ref": "core-ref", "uid": "ITEM-CORE", "stake_type_uid": "STK-LND-PCR",
                                "stake_ref_uid": "deed-1", "asset_kind": "power_core"}]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        result = build_preview(report, [{"deed_uid": "deed-1", "group_id": "power_core", "action": "unstake",
                                         "asset_ref": "core-ref"}], account="player0006",
                               staged_worksites=[{"deed_uid": "deed-1", "target": "essence"}])
    assert result["combined_worksite_deeds"] == []
    assert "no power source" in result["parked_worksites"][0]["reason"]
    assert "deed-1" not in result["parked_worksites"][0]["reason"]


def test_board_new_capture_clears_only_errored_previews():
    result = run_in_module_context(r"""
CERES_PREVIEWS.set('bad', { error: 'refused' });
CERES_PREVIEWS.set('good', { payload: { chunks: [] } });
clearErroredPreviewsOnCapture('capture-a', 'capture-a');
if (!CERES_PREVIEWS.has('bad')) throw Error('same capture cleared refusal');
clearErroredPreviewsOnCapture('capture-a', 'capture-b');
if (CERES_PREVIEWS.has('bad') || !CERES_PREVIEWS.has('good')) throw Error('new capture reset wrong previews');
console.log('ok');
""")
    assert "ok" in result.stdout


def test_client_pending_plot_reasks_only_waiting_move_while_ready_move_stays_signable():
    result = run_in_module_context(r"""
(async () => {
  BOARD = { player: 'player0006', generated_at: 'capture-a', plots: [] };
  S.CERES_CHECKOUT_OPEN = true;
  CERES_STAGE.push(
    { deed_uid: 'waiting', group_id: 'power_core', action: 'stake', asset_ref: 'wait-core' },
    { deed_uid: 'ready', group_id: 'power_core', action: 'stake', asset_ref: 'ready-core' },
  );
  CERES_STAGED_WORKSITES.set('waiting', { target: 'grain', timeCrystals: 0 });
  const pending = { account: 'player0006', chunks: [], excluded_moves: [
    { index: 0, deed_uid: 'waiting', action: 'stake', asset_ref: 'wait-core', reason: "Waiting for this plot's worker details. Ceres will check again." }
  ], parked_worksites: [{ deed_uid: 'waiting', reason: 'Waiting for worker details on this plot.' }], waiting_plot_deeds: ['waiting'] };
  const complete = { account: 'player0006', chunks: [], excluded_moves: [], parked_worksites: [], waiting_plot_deeds: [] };
  const calls = [], timers = [];
  setTimeout = fn => { timers.push(fn); return timers.length; };
  fetch = async (_url, options) => {
    const body = JSON.parse(options.body); calls.push(body);
    return { ok: true, status: 200, json: async () => calls.length === 1 ? pending : complete };
  };
  await requestOperationPreview({ scope: 'portfolio' });
  const first = CERES_PREVIEWS.get(CERES_PORTFOLIO_KEY);
  if (first.loading || first.stagedSnapshot.length !== 1 || first.stagedSnapshot[0].deed_uid !== 'ready') throw Error('ready plot was blocked');
  if (!CERES_STAGE[0]._worksite_parked_reason || checkoutSignableEntries().length !== 1) throw Error('waiting reason or signing filter missing');
  if (!CERES_STAGED_WORKSITES.get('waiting').parkedReason?.startsWith('Waiting')) throw Error('plain worksite reason missing');
  if (timers.length !== 1) throw Error('pending re-ask was not scheduled');
  timers.shift()();
  for (let i = 0; i < 30 && (calls.length < 3 || CERES_STAGE[0]._worksite_parked_reason); i++) await Promise.resolve();
  if (calls.length !== 3) throw Error(`expected pending re-ask and full refresh, got ${calls.length}`);
  if (calls[1].moves.length !== 1 || calls[1].moves[0].deed_uid !== 'waiting') throw Error('re-ask included unrelated plot');
  if (calls[1].staged_worksites.length !== 1 || calls[1].staged_worksites[0].deed_uid !== 'waiting') throw Error('re-ask lost waiting worksite');
  if (CERES_STAGE[0]._worksite_parked_reason) throw Error('ready plot remained parked');
  if (CERES_STAGED_WORKSITES.get('waiting').parkedReason) throw Error('ready worksite remained parked');
  console.log('ok');
})().catch(error => { console.error(error); process.exitCode = 1; });
""")
    assert "ok" in result.stdout


def test_parked_entries_leave_checkout_assets_and_other_signatures_available():
    result = run_in_module_context(r"""
CERES_STAGE.push(
  { deed_uid: 'waiting', group_id: 'worker', action: 'stake', asset_ref: 'wait-card', _worksite_parked_reason: 'Waiting for details' },
  { deed_uid: 'ready', group_id: 'worker', action: 'unstake', asset_ref: 'ready-card' },
);
const signing = checkoutSignableEntries();
if (signing.length !== 1 || signing[0].deed_uid !== 'ready') throw Error('parked asset blocks run');
if (checkoutSignableEntries(true).length !== 2) throw Error('preview lost waiting entry');
if (!CERES_STAGE[0]._worksite_parked_reason) throw Error('parked reason was lost');
console.log('ok');
""")
    assert "ok" in result.stdout


def test_excluded_synthetic_unstake_marks_its_source_move_waiting():
    result = run_in_module_context(r"""
BOARD = { player: 'player0006', plots: [] };
const move = { deed_uid: 'target', _source_deed_uid: 'source', group_id: 'worker',
  action: 'stake', asset_ref: 'moved-card' };
CERES_STAGE.push(move);
const [synthetic] = checkoutSignableEntries(true);
if (!synthetic?._synthetic || synthetic.deed_uid !== 'source') throw Error('expected linked source unstake');
setPreviewParkedReason(synthetic, 'Waiting for worker details');
if (move._worksite_parked_reason !== 'Waiting for worker details') throw Error('source move did not retain reason');
if (checkoutSignableEntries().length) throw Error('source unstake was left signable');
console.log('ok');
""")
    assert "ok" in result.stdout


def test_parked_asset_does_not_stop_combine_and_deed_lock_run():
    result = run_in_module_context(r"""
(async () => {
  BOARD = { player: 'player0006', plots: [] };
  CERES_STAGE.push({ deed_uid: 'waiting', group_id: 'worker', action: 'stake',
    asset_ref: 'wait-card', _worksite_parked_reason: 'Waiting for worker details' });
  STAGED_PLOT_LOCKS.set('lock-plot', { deed_uid: 'lock-plot', action: 'lock' });
  const signed = [];
  preparePlanCombineRun = async () => ({ choice: 'all', reviews: [{ id: 'combine', build: {} }] });
  signPlanCombine = async () => { signed.push('combine'); };
  freshRowForWorksiteSigning = async () => ({ deed_uid: 'lock-plot' });
  signPlotLockReview = async () => { signed.push('lock'); };
  const result = await confirmCheckoutWithWorksites();
  if (!result.ok || signed.join(',') !== 'combine,lock') throw Error(`run stopped before other signatures: ${JSON.stringify(result)} ${signed}`);
  if (CERES_STAGE.length !== 1 || !CERES_STAGE[0]._worksite_parked_reason) throw Error('parked asset was lost');
  console.log('ok');
})().catch(error => { console.error(error); process.exitCode = 1; });
""")
    assert "ok" in result.stdout


def test_preparing_summary_ends_after_final_refusal():
    result = run_in_module_context(r"""
if (!checkoutPreparingSigningDetails({ loading: true, payload: null }, false)) throw Error('loading summary missing');
if (checkoutPreparingSigningDetails({ loading: false, error: 'refused', payload: null }, false)) throw Error('final refusal still says preparing');
if (checkoutPreparingSigningDetails({ loading: true, payload: null }, true)) throw Error('standalone signing says preparing');
console.log('ok');
""")
    assert "ok" in result.stdout
