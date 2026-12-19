""": filtered errors and first-clear parking keep only complete moves signable."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from ceres import routes_op_preview
from ceres.op_preview import PreviewValidationError, build_preview
from tests.ceres.test_op_preview import _plot, _report
from tests.ceres.vm_context import run_in_module_context


STATIC = Path(__file__).parents[2] / "ceres" / "static"


def _first_clear(plot):
    plot["facts"].update({"terrain": "plains", "region": "PR-1"})
    plot["facts"].pop("worksite_type", None)
    plot.pop("worksite_facts", None)
    plot["diagnostics"] = [{"type": "no_worksite"}]
    return plot


def _signed_ops(preview):
    return [json.loads(op[1]["json"]) for chunk in preview["chunks"] for op in chunk["operations"]]


@pytest.mark.parametrize("code", ["asset_absent", "invalid_asset"])
def test_waiting_move_before_invalid_ready_move_keeps_original_error_index(monkeypatch, code):
    report = _report()
    report["plots"][0]["asset_fetch"] = {"worker_detail_pending": ["old-ref"]}
    report["plots"].append(_plot("ready", workers=0))
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda request, player: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda request, account: (object(), report))
    monkeypatch.setattr(routes_op_preview.capture_mod, "load_card_pool", lambda value: value)
    monkeypatch.setattr(routes_op_preview.capture_mod, "read_plots_live",
                        lambda config, account, touched, stored: {"report": report, "failed": []})

    def invalid(_report, moves, **kwargs):
        assert len(moves) == 1 and moves[0]["deed_uid"] == "ready"
        raise PreviewValidationError([{"index": 0, "deed_uid": "ready", "asset_ref": "gone",
                                       "code": code, "reason": "asset is unavailable"}])

    monkeypatch.setattr(routes_op_preview, "build_preview", invalid)
    body = {"moves": [
        {"deed_uid": "deed-1", "group_id": "worker", "action": "unstake", "asset_ref": "old-ref"},
        {"deed_uid": "ready", "group_id": "worker", "action": "unstake", "asset_ref": "gone"},
    ]}
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(HTTPException) as caught:
        routes_op_preview._preview(None, body, request, None)
    assert caught.value.status_code == 409
    if code == "asset_absent":
        assert caught.value.detail == {"code": "plan_changed", "moves": [1]}
    else:
        assert caught.value.detail["errors"][0]["index"] == 1


def test_first_clear_parks_addition_and_build_but_signs_independent_removal():
    report = _report()
    report["plots"][0] = _first_clear(report["plots"][0])
    moves = [
        {"deed_uid": "deed-1", "group_id": "worker", "action": "unstake", "asset_ref": "old-ref"},
        {"deed_uid": "deed-1", "group_id": "worker", "action": "stake", "asset_ref": "new-ref", "slot_index": 0},
    ]
    result = build_preview(report, moves, account="player0006",
                           staged_worksites=[{"deed_uid": "deed-1", "target": "grain"}])
    assert [entry["index"] for entry in result["excluded_moves"]] == [1]
    assert [entry["deed_uid"] for entry in result["parked_worksites"]] == ["deed-1"]
    assert result["combined_worksite_deeds"] == []
    ops = _signed_ops(result)
    assert len(ops) == 1
    assert "unstake" in ops[0]
    assert "CARD-OLD" in json.dumps(ops[0])
    assert "CARD-NEW" not in json.dumps(ops)


@pytest.mark.parametrize("worksite_order", [("A", "B"), ("B", "A")])
def test_later_source_parking_rebuilds_earlier_first_clear_and_keeps_plain_removal(worksite_order):
    report = _report()
    a = _first_clear(_plot("A", powered=True, workers=1))
    b = _first_clear(_plot("B", powered=True, workers=2))
    report["plots"] = [a, b]
    report["workers"][0]["stake_ref_uid"] = "B"
    report["workers"].append({**report["workers"][0], "asset_ref": "other-ref", "uid": "CARD-OTHER", "slot": 2})
    report["workers"].append({**report["workers"][0], "asset_ref": "a-ref", "uid": "CARD-A", "stake_ref_uid": "A"})
    report["bonus_assets"] = [{"asset_ref": "runi-ref", "uid": "CARD-RUNI",
                               "stake_type_uid": "STK-LND-RUNI", "stake_ref_uid": "B"}]
    moves = [
        {"deed_uid": "A", "group_id": "runi", "action": "stake", "asset_ref": "runi-ref"},
        {"deed_uid": "B", "group_id": "worker", "action": "unstake", "asset_ref": "other-ref"},
    ]
    result = build_preview(report, moves, account="player0006",
                           staged_worksites=[{"deed_uid": deed, "target": "grain"} for deed in worksite_order])
    assert [entry["index"] for entry in result["excluded_moves"]] == [0]
    assert [entry["deed_uid"] for entry in result["parked_worksites"]] == ["B"]
    assert result["combined_worksite_deeds"] == ["A"]
    ops = _signed_ops(result)
    assert len(ops) == 2
    assert "CARD-OTHER" in json.dumps(ops)
    assert "CARD-RUNI" not in json.dumps(ops)
    assert any(op.get("op") == "worksite_grain_construction" for op in ops)


@pytest.mark.parametrize("reverse_pair", [False, True])
def test_first_clear_parking_excludes_both_explicit_item_move_entries(reverse_pair):
    report = _report()
    report["plots"] = [_first_clear(_plot("B", powered=True, workers=1)), _plot("A", workers=0)]
    report["workers"][0]["stake_ref_uid"] = "B"
    report["bonus_assets"] = [{"asset_ref": "item-ref", "uid": "ITEM-TOTEM",
                               "stake_type_uid": "STK-LND-TOT", "stake_ref_uid": "B",
                               "asset_kind": "totem", "player": "player0006"}]
    pair = [
        {"deed_uid": "B", "group_id": "totem", "action": "unstake", "asset_ref": "item-ref"},
        {"deed_uid": "A", "group_id": "totem", "action": "stake", "asset_ref": "item-ref"},
    ]
    moves = [{"deed_uid": "B", "group_id": "worker", "action": "unstake", "asset_ref": "old-ref"}]
    moves.extend(reversed(pair) if reverse_pair else pair)
    result = build_preview(report, moves, account="player0006",
                           staged_worksites=[{"deed_uid": "B", "target": "grain"}])
    assert {entry["index"] for entry in result["excluded_moves"]} == {1, 2}
    assert result["combined_worksite_deeds"] == []
    ops = _signed_ops(result)
    assert len(ops) == 1
    assert "CARD-OLD" in json.dumps(ops)
    assert "ITEM-TOTEM" not in json.dumps(ops)


def test_undo_blocking_build_repreviews_parked_move_and_clears_old_flags():
    checkout = (STATIC / "checkout.js").read_text()
    assert "parkedCandidates = checkoutSignableEntries(true).length > signable.length" in checkout
    assert "retryWaitingPreview || parkedCandidates" in checkout
    run_in_module_context(r"""
(async () => {
  const first = {deed_uid:'B', group_id:'totem', action:'unstake', asset_ref:'item-ref'};
  const second = {deed_uid:'A', group_id:'totem', action:'stake', asset_ref:'item-ref'};
  CERES_STAGE.push(first, second);
  CERES_STAGED_WORKSITES.set('B', {target:'grain', parkedReason:null});
  let asks = 0;
  fetch = async () => ({ok:true, status:200, json:async () => {
    asks++;
    return {account:'alice', chunks:[], excluded_moves: asks === 1
      ? [{index:0, reason:'Blocked by first clear'}, {index:1, reason:'Blocked by first clear'}]
      : [], parked_worksites: asks === 1 ? [{deed_uid:'B', reason:'Blocked by first clear'}] : []};
  }});
  await requestOperationPreview({scope:'portfolio'});
  if (!first._worksite_parked_reason || !second._worksite_parked_reason) throw Error('move was not parked');
  if (checkoutSignableEntries().length || checkoutSignableEntries(true).length !== 2) throw Error('parked move gate fixture');
  await unstageWorksiteBuild('B');
  if (CERES_PREVIEWS.has(CERES_PORTFOLIO_KEY)) throw Error('undo did not invalidate preview');
  await requestOperationPreview({scope:'portfolio'});
  if (asks !== 2 || first._worksite_parked_reason || second._worksite_parked_reason) throw Error('old parked flags survived fresh preview');
  if (checkoutSignableEntries().length !== 2) throw Error('remaining move is not signable');
})().catch(error => { console.error(error); process.exitCode = 1; });
""", entry=STATIC / "operations.js")
