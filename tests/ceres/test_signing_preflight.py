""": construction preflight, atomic stake dependency, and game refusal text."""

import json
from unittest.mock import patch

import pytest

from fides_land.ops import LandOpError
from ceres.op_preview import build_preview
from ceres.worksite_broadcast import build_worksite_change
from ceres.building_broadcast import build_building_preview
from ceres.routes_confirm import game_op_verdict
from tests.ceres.test_sign_stuck import _existing_plot
from tests.ceres.test_op_preview import _report
from tests.ceres.test_worksite_broadcast import _plot as worksite_plot, _report as worksite_report
from tests.ceres.test_building_ops import _building_report


def test_timed_worksite_refuses_empty_or_zero_pp_and_efficiency():
    plot = worksite_plot(worker_count=0)
    with pytest.raises(LandOpError, match="no workers staked"):
        build_worksite_change(worksite_report(plot), plot["deed_uid"], "research", account="player0006")
    plot["staking_facts"].update(worker_count=1, total_construction_pp=0)
    with pytest.raises(LandOpError, match="no production power"):
        build_worksite_change(worksite_report(plot), plot["deed_uid"], "research", account="player0006")
    plot["staking_facts"].update(total_construction_pp=100, efficiency=0)
    with pytest.raises(LandOpError, match="Dark Energy efficiency"):
        build_worksite_change(worksite_report(plot), plot["deed_uid"], "research", account="player0006")


def test_staged_workers_and_instant_worksite_bypass_live_zero_pp():
    plot = worksite_plot(worker_count=0)
    plot["staking_facts"].update(total_construction_pp=0, efficiency=1)
    op, _, _ = build_worksite_change(worksite_report(plot), plot["deed_uid"], "research",
                                     account="player0006", staged_worker_count=1, staged_workers_changed=True)
    assert op
    # The captured client exempts a fully funded instant build from the PP check.
    plot["facts"]["time_crystal_value"] = 10000
    with patch("ceres.worksite_broadcast.land199.active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        op, _, _ = build_worksite_change(worksite_report(plot), plot["deed_uid"], "grain",
                                         account="player0006", time_crystals=5)
    assert op


def test_existing_worksite_worker_stake_and_build_share_one_transaction():
    report = _report()
    report["plots"].append(_existing_plot("staffed", powered=True))
    report["plots"][1]["staking_facts"]["worker_count"] = 0
    report["workers"] = []
    moves = [{"deed_uid": "staffed", "group_id": "worker", "action": "stake", "asset_ref": "new-ref", "slot_index": 0}]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        ready = build_preview(report, moves, account="player0006", staged_worksites=[{"deed_uid": "staffed", "target": "essence"}])
        split = build_preview(report, moves, account="player0006", max_ops_per_tx=1,
                              staged_worksites=[{"deed_uid": "staffed", "target": "essence"}])
    assert ready["chunk_count"] == 1 and ready["chunks"][0]["op_count"] == 2
    assert split["parked_worksites"] and split["chunks"][0]["op_count"] == 1
    assert all("construction" not in json.dumps(chunk["operations"]) for chunk in split["chunks"])


@pytest.mark.parametrize("build_order", [("deed-1", "peer"), ("peer", "deed-1")])
def test_cross_plot_last_worker_move_parks_source_build_in_both_orders(build_order):
    report = _report()
    report["plots"][0]["facts"].update(terrain="plains", region="PR-TST-1", status="occupied", magic_type="neutral")
    report["plots"].append(_existing_plot("peer", powered=True))
    report["workers"].append({
        "asset_ref": "peer-ref", "uid": "CARD-PEER", "stake_type_uid": "STK-LND-WKR",
        "stake_ref_uid": "peer", "slot": 1, "asset_kind": "worker_card", "name": "Peer",
        "delegated_to": None, "rental_type": None,
    })
    moves = [{"deed_uid": "deed-1", "group_id": "worker", "action": "stake",
              "asset_ref": "peer-ref", "slot_index": 1}]
    builds = [{"deed_uid": uid, "target": "essence"} for uid in build_order]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True), patch("ceres.op_preview._cooldown_refusal", return_value=None):
        result = build_preview(report, moves, account="player0006", staged_worksites=builds)
    assert {row["deed_uid"] for row in result["parked_worksites"]} == {"peer"}
    assert result["combined_worksite_deeds"] == ["deed-1"]
    ops = [json.loads(op[1]["json"]) for chunk in result["chunks"] for op in chunk["operations"]]
    assert ops[-1]["op"] == "worksite_essence_construction"
    assert ops[-1]["deed_uids"] == ["deed-1"]
    assert all("worksite_essence_construction" not in str(op) or op.get("deed_uids") != ["peer"] for op in ops)
    assert result["chunk_count"] == 1


@pytest.mark.parametrize("build_order", [("deed-1", "peer"), ("peer", "deed-1")])
@pytest.mark.parametrize("max_ops", [3, 4])
def test_cross_plot_move_groups_both_builds_in_both_orders(build_order, max_ops):
    report = _report()
    report["plots"][0]["facts"].update(terrain="plains", region="PR-TST-1", status="occupied", magic_type="neutral")
    report["plots"].append(_existing_plot("peer", powered=True))
    report["plots"][1]["staking_facts"]["worker_count"] = 2
    report["workers"].extend([
        {"asset_ref": ref, "uid": uid, "stake_type_uid": "STK-LND-WKR",
         "stake_ref_uid": "peer", "slot": slot, "asset_kind": "worker_card", "name": ref,
         "delegated_to": None, "rental_type": None}
        for ref, uid, slot in (("peer-ref", "CARD-PEER", 1), ("peer-stay", "CARD-STAY", 2))
    ])
    moves = [{"deed_uid": "deed-1", "group_id": "worker", "action": "stake",
              "asset_ref": "peer-ref", "slot_index": 1}]
    builds = [{"deed_uid": uid, "target": "essence"} for uid in build_order]
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True), patch("ceres.op_preview._cooldown_refusal", return_value=None):
        result = build_preview(report, moves, account="player0006", staged_worksites=builds,
                               max_ops_per_tx=max_ops)
    ops = [json.loads(op[1]["json"]) for chunk in result["chunks"] for op in chunk["operations"]]
    assert "unstake" in ops[0] and "stake" in ops[1]
    if max_ops == 3:
        assert {row["deed_uid"] for row in result["parked_worksites"]} == {"deed-1", "peer"}
        assert result["combined_worksite_deeds"] == []
        assert len(ops) == 2
    else:
        assert result["parked_worksites"] == []
        assert set(result["combined_worksite_deeds"]) == {"deed-1", "peer"}
        assert result["chunk_count"] == 1
        assert len(ops) == 4
        assert {tuple(op["deed_uids"]) for op in ops[2:]} == {("deed-1",), ("peer",)}


@pytest.mark.parametrize("reverse_pair", [False, True])
@pytest.mark.parametrize("build_order", [("deed-1", "peer"), ("peer", "deed-1")])
@pytest.mark.parametrize("limit", ["fits", "ops", "bytes"])
def test_existing_worksite_linked_totem_pair_stays_ordered_or_parks(reverse_pair, build_order, limit):
    report = _report()
    report["plots"][0]["facts"].update(terrain="plains", region="PR-TST-1", status="occupied", magic_type="neutral")
    report["plots"].append(_existing_plot("peer", powered=True))
    report["workers"].append({**report["workers"][0], "asset_ref": "peer-worker",
                              "uid": "CARD-PEER", "stake_ref_uid": "peer"})
    report["bonus_assets"] = [{"asset_ref": "totem-ref", "uid": "ITEM-TOTEM",
                               "stake_type_uid": "STK-LND-TOT", "stake_ref_uid": "peer",
                               "asset_kind": "totem", "player": "player0006"}]
    pair = [{"deed_uid": "peer", "group_id": "totem", "action": "unstake", "asset_ref": "totem-ref"},
            {"deed_uid": "deed-1", "group_id": "totem", "action": "stake", "asset_ref": "totem-ref"}]
    moves = list(reversed(pair)) if reverse_pair else pair
    builds = [{"deed_uid": uid, "target": "essence"} for uid in build_order]
    patches = (patch("ceres.op_preview.land199_active", return_value=True),
               patch("ceres.worksite_swap.land199.active", return_value=True))
    with patches[0], patches[1]:
        fitted = build_preview(report, moves, account="player0006", staged_worksites=builds)
        options = {"max_ops_per_tx": 3} if limit == "ops" else (
            {"max_bytes_per_tx": fitted["chunks"][0]["serialized_bytes"] - 1} if limit == "bytes" else {})
        result = build_preview(report, moves, account="player0006", staged_worksites=builds, **options)
    ops = [json.loads(op[1]["json"]) for chunk in result["chunks"] for op in chunk["operations"]]
    assert "unstake" in json.dumps(ops[0]) and "stake" in json.dumps(ops[1])
    assert "ITEM-TOTEM" in json.dumps(ops[:2])
    if limit == "fits":
        assert result["parked_worksites"] == []
        assert result["chunk_count"] == 1
        assert len(ops) == 4
        assert set(result["combined_worksite_deeds"]) == {"deed-1", "peer"}
    else:
        assert {row["deed_uid"] for row in result["parked_worksites"]} == {"deed-1", "peer"}
        assert all("construction follows once the moves are confirmed" in row["reason"]
                   for row in result["parked_worksites"])
        assert all(row["reason_kind"] == "after-moves" and row["governing_move_indexes"] == [0, 1]
                   for row in result["parked_worksites"])
        assert result["combined_worksite_deeds"] == []
        assert len(ops) == 2


def test_specific_per_operation_refusal_wins_over_generic_wrapper():
    operation = ["custom_json", {"id": "sm_land_operation", "json": '{"op":"worksite_helio_construction"}'}]
    tx = "a" * 40 + "-1"
    info = {"id": tx, "player": "player0006", "type": "land_operation", "data": operation[1]["json"],
            "success": False, "error": "The transaction failed",
            "result": '{"success":false,"result":{"success":false,"error":"No PP on selected plot"}}'}
    assert game_op_verdict(info, "player0006", operation, tx)["error"] == "No PP on selected plot"


def test_timed_building_refuses_zero_workers_and_instant_build_is_exempt():
    report = _building_report()
    report["plots"][0]["staking_facts"] = {"worker_count": 0, "total_construction_pp": 0, "efficiency": 0}
    with pytest.raises(LandOpError, match="no workers staked"):
        build_building_preview(report, "D-1", account="player0006", bldg_type="assembly", target_level=1)
    instant = build_building_preview(report, "D-1", account="player0006", bldg_type="assembly",
                                     target_level=1, time_crystals=1)
    assert instant["time_crystals"] > 0


def test_timed_building_with_workers_and_pp_allows_zero_regional_efficiency():
    report = _building_report()
    report["plots"][0]["staking_facts"] = {"worker_count": 2, "total_construction_pp": 100,
                                             "efficiency": 0, "is_runi_staked": False}
    result = build_building_preview(report, "D-1", account="player0006", bldg_type="assembly", target_level=1)
    assert result["kind"] == "building_construction"
