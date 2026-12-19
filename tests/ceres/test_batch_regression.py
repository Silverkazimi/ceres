""": accepted paired stakes must survive a lagging live roster."""

import copy
import json
from unittest.mock import patch

from ceres.op_preview import build_preview
from fides_land.verify import LandVerificationSpec
from tests.ceres.test_sign_stuck import _existing_plot
from tests.ceres.test_op_preview import _report


def _three_plot_preview(start=0):
    report = _report()
    report.update(plots=[], workers=[], cards=[])
    moves = []
    builds = []
    for index in range(3):
        uid = f"deed-{index}"
        plot = _existing_plot(uid, powered=True)
        plot["staking_facts"].update(worker_count=0, total_construction_pp=0, efficiency=1)
        report["plots"].append(plot)
        card = copy.deepcopy(_report()["cards"][0])
        card["asset_ref"] = f"new-{index}"
        card["uid"] = card["facts"]["uid"] = f"CARD-{index}"
        report["cards"].append(card)
        if index >= start:
            moves.append({"deed_uid": uid, "group_id": "worker", "action": "stake",
                          "asset_ref": f"new-{index}", "slot_index": 0})
            builds.append({"deed_uid": uid, "target": "essence"})
    with patch("ceres.op_preview.land199_active", return_value=True), patch("ceres.worksite_swap.land199.active", return_value=True):
        return build_preview(report, moves, account="player0006", staged_worksites=builds)


def test_three_independent_plots_pair_stake_before_construction_and_confirm_with_lagging_rosters():
    preview = _three_plot_preview()
    assert preview["parked_worksites"] == []
    assert preview["chunk_count"] == 3
    # After the first game verdict, the previous plot's live worker roster can
    # remain empty. A new preview of the two unsigned plots stays signable.
    remaining = _three_plot_preview(start=1)
    assert remaining["parked_worksites"] == []
    assert remaining["chunk_count"] == 2
    stale_assets = {"status": "success", "data": {"cards": [], "items": []}}
    for index, chunk in enumerate(preview["chunks"]):
        assert chunk["purpose"] == "existing_worksite_power"
        assert [op[1]["id"] for op in chunk["operations"]] == ["sm_stake_change", "sm_land_operation"]
        bodies = [json.loads(op[1]["json"]) for op in chunk["operations"]]
        assert bodies[0]["deed_uid"] == bodies[1]["deed_uids"][0] == f"deed-{index}"
        assert bodies[1]["op"] == "worksite_essence_construction"
        spec = LandVerificationSpec(
            lambda _uid: stale_assets,
            fetch_worksite_facts=lambda _uid: {"project_type": "worksite_essence_construction"},
            paired_construction_accepted=True,
        )
        assert spec.check_domain("op-preview", [op[1] for op in chunk["operations"]])["status"] == "domain_verified"


def test_paired_stake_still_waits_for_worksite_and_game_acceptance():
    chunk = _three_plot_preview()["chunks"][0]
    ops = [op[1] for op in chunk["operations"]]
    stale_assets = {"status": "success", "data": {"cards": [], "items": []}}
    pending_game = LandVerificationSpec(
        lambda _uid: stale_assets,
        fetch_worksite_facts=lambda _uid: {"project_type": "worksite_essence_construction"},
    )
    assert pending_game.check_domain("op-preview", ops)["status"] == "domain_pending"
    pending_worksite = LandVerificationSpec(
        lambda _uid: stale_assets,
        fetch_worksite_facts=lambda _uid: {"project_type": "worksite_essence"},
        paired_construction_accepted=True,
    )
    assert pending_worksite.check_domain("op-preview", ops)["status"] == "domain_pending"
