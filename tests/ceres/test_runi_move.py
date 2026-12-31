"""A Runi moves from one plot to another in one transaction: the game puts no cooldown on it (maintainer's bug of 2026-12-31).

Before: only its removal was signed, the page then waited for a 72-hour cooldown that does not exist, and after a reload the removal was signed a second time.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import ceres.capture as capture_mod
import ceres.routes_op_preview as route
from ceres.board import RUNI_CARD_DETAIL_ID
from ceres.op_preview import build_preview, place_runis_by_live_plots
from tests.ceres.test_op_preview import _plot
from tests.ceres.vm_context import run_in_module_context

READ_PLOTS_LIVE = capture_mod.read_plots_live  # the real reader, taken before conftest's per-test stand-in
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 31, 17, 16, tzinfo=timezone.utc)
RUNI, UID = "runi-ref", "C2-505-0000000001"
STAKE = {"deed_uid": "a-target", "group_id": "runi", "slot_index": 0, "action": "stake", "asset_ref": RUNI}
UNSTAKE = {"deed_uid": "z-source", "group_id": "runi", "slot_index": 0, "action": "unstake", "asset_ref": RUNI}


def report(on_source=True, **facts):
    card = {"asset_ref": RUNI, "uid": UID, "classification": {"bucket": "staked"},
            "facts": {"uid": UID, "card_detail_id": RUNI_CARD_DETAIL_ID, "player": "alice", "stake_ref_uid": "z-source", "stake_type_uid": "STK-LND-RUNI", "stake_end_date": None, **facts}}
    worker = {"asset_ref": RUNI, "uid": UID, "card_detail_id": RUNI_CARD_DETAIL_ID, "player": "alice", "stake_ref_uid": "z-source", "stake_type_uid": "STK-LND-RUNI", "slot": 0}
    return {"plots": [_plot("z-source", workers=0), _plot("a-target", workers=0)], "workers": [worker] if on_source else [], "cards": [card], "bonus_assets": []}


def operations(data, moves):
    preview = build_preview(data, moves, account="alice", now=NOW)
    assert preview["chunk_count"] == 1
    return preview, [json.loads(op[1]["json"]) for op in preview["chunks"][0]["operations"]]


@pytest.mark.parametrize("moves", [[STAKE], [UNSTAKE, STAKE], [STAKE, UNSTAKE]])
def test_the_removal_and_the_placement_go_in_one_transaction(moves):
    preview, ops = operations(report(), moves)
    assert [op["deed_uid"] for op in ops] == ["z-source", "a-target"]
    assert ops[0]["unstake"]["cards"] == [{"card_uid": UID}] and not ops[0]["stake"]["cards"]
    assert ops[1]["stake"]["cards"][0]["card_uid"] == UID and not ops[1]["unstake"]["cards"]
    assert all(part["done"] for part in preview["chunks"][0]["moves"])


def test_a_runi_that_already_left_is_not_removed_again():
    """The plots were read just now; the older collection still says "on the old plot"."""
    stale = report(on_source=False)
    assert len(operations(stale, [STAKE])[1]) == 2   # what was signed on 2026-12-31
    _, ops = operations(place_runis_by_live_plots(stale, ["a-target", "z-source"]), [STAKE])
    assert [op["deed_uid"] for op in ops] == ["a-target"] and not ops[0]["unstake"]["cards"]


def test_only_a_plot_that_was_really_read_corrects_the_collection():
    stale = report(on_source=False)
    assert place_runis_by_live_plots(stale, ["a-target"]) is stale          # its old plot was not read
    here = report()
    assert place_runis_by_live_plots(here, ["a-target", "z-source"]) is here   # it is still there
    worker = report(on_source=False, card_detail_id=107, stake_type_uid="STK-LND-WKR")
    assert place_runis_by_live_plots(worker, ["z-source"]) is worker          # a worker has a cooldown: never freed here


@pytest.fixture
def server(monkeypatch):
    """The real route, live reader and merge; only the game's own answer is a stand-in: the Runi is on no plot any more."""
    stored = report(on_source=False)
    stored["generated_at"] = "2026-12-31T17:15:30Z"
    for number, plot in enumerate(stored["plots"], 1):
        plot.setdefault("facts", {})["plot_id"] = number
        plot["asset_fetch"] = {"status": "retrieved"}
    asked = []

    def read_plot(player, uid, plot_id):
        asked.append(uid)
        return {"plots": [plot for plot in json.loads(json.dumps(stored["plots"])) if plot["deed_uid"] == uid], "workers": [], "bonus_assets": []}

    monkeypatch.setattr(route, "player_for_request", lambda request, player: "alice")
    monkeypatch.setattr(route, "_snapshot", lambda request, player: (SimpleNamespace(stale_after_seconds=3600), stored))
    monkeypatch.setattr(route, "load_details_by_id", lambda: {})
    monkeypatch.setattr(capture_mod, "load_card_pool", lambda data: data)
    monkeypatch.setattr(capture_mod, "read_plot_live", read_plot)
    monkeypatch.setattr(capture_mod, "read_plots_live", READ_PLOTS_LIVE)
    return SimpleNamespace(asked=asked, preview=lambda moves: route._preview(None, {"moves": moves, "capture_generated_at": stored["generated_at"]}, None, "alice"))


def test_after_a_confirmed_removal_the_server_asks_the_old_plot_and_signs_only_the_placement(server):
    """A confirmed card change reads the plots again but not the collection, which still names the old plot."""
    preview = server.preview([STAKE])
    assert sorted(server.asked) == ["a-target", "z-source"]
    ops = [json.loads(op[1]["json"]) for chunk in preview["chunks"] for op in chunk["operations"]]
    assert [op["deed_uid"] for op in ops] == ["a-target"] and not ops[0]["unstake"]["cards"]


def test_a_staged_removal_that_already_happened_is_named_as_outdated(server):
    """The page then takes only this change out and prepares the rest again."""
    with pytest.raises(HTTPException) as refused:
        server.preview([UNSTAKE, STAKE])
    assert refused.value.status_code == 409 and refused.value.detail == {"code": "plan_changed", "moves": [0]}


def test_the_page_signs_a_runi_move_at_once_and_a_worker_move_in_two_steps():
    run_in_module_context(r"""
(async()=>{
BOARD={player:'alice',plots:[{deed_uid:'source'},{deed_uid:'target'}]};
const move=(group,extra)=>({deed_uid:'target',group_id:group,slot_index:0,action:'stake',asset_ref:'card',_source_deed_uid:'source',cooldown:{ready:true,state:'ready'},...extra});
const runi=move('runi'), worker=move('worker',{cooldown:{ready:false,state:'staked'}});
CERES_STAGE.push(runi);
if(stageSetAside(runi)!==null)throw Error('a Runi waits');
let signed=checkoutSignableEntries();
if(signed.length!==1||signed[0]!==runi)throw Error('the Runi is not signed as one change');
runi._unstake_tx='signed-by-1.18.0';
if(stageSetAside(runi)!=='sent'||checkoutSignableEntries().length)throw Error('its removal would be signed twice');
runi._source_deed_uid=null;
if(stageSetAside(runi)!==null||checkoutSignableEntries().length!==1)throw Error('the placement must follow once it left');
CERES_STAGE.length=0;CERES_STAGE.push(worker);
if(stageSetAside(worker)!=='elsewhere')throw Error('a worker must be removed first');
signed=checkoutSignableEntries();
if(signed.length!==1||!signed[0]._synthetic||signed[0].action!=='unstake')throw Error('a worker move starts with its removal');
})().then(()=>process.exit(0),e=>{console.error(e);process.exit(1)});
""", entry=ROOT / "ceres/static/checkout.js")


def test_a_removal_that_was_signed_alone_leaves_the_runi_ready():
    run_in_module_context(r"""
BOARD={player:'alice',plots:[]};
for (const [group, ready] of [['runi', true], ['worker', false]]) {
  CERES_STAGE.length=0;
  const parent={deed_uid:'target',group_id:group,slot_index:0,action:'stake',asset_ref:'card',_source_deed_uid:'source'};
  CERES_STAGE.push(parent);
  applyConfirmedRestake({txId:'tx',_restake:{asset_ref:'card',target_deed_uid:'target',group_id:group,slot_index:0}});
  if(parent.cooldown.ready!==ready||parent._source_deed_uid!==null){console.error(group, JSON.stringify(parent));process.exit(1);}
}
process.exit(0);
""", entry=ROOT / "ceres/static/operations.js")
