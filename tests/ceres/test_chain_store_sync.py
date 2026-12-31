""": opt-in space validates chain shape and merges two devices safely."""
from copy import deepcopy
from pathlib import Path

import pytest

from ceres.player_space import SpaceError, validate_payload
from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"


def plan(state="planned"):
    return {"version": 2, "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-02T00:00:00Z",
            "state": state, "origin": {"kind": "picker", "asset_uid": "C-A"}, "card": {"name": "Card"},
            "expected": {"bcx": 2}, "inputs": [{"uid": "C-A", "cc": 1, "kind": "staked", "status": "active", "unstake": None}]}


def test_server_accepts_shape_and_rejects_oversize_and_duplicate_inputs():
    valid = {"plans": {}, "chains": {"cc-one": plan()}}
    validate_payload("staged", valid)
    with pytest.raises(SpaceError):
        validate_payload("staged", {"chains": {f"cc-{i}": plan() for i in range(201)}})
    broken = deepcopy(valid)
    broken["chains"]["cc-one"]["inputs"].append(deepcopy(broken["chains"]["cc-one"]["inputs"][0]))
    with pytest.raises(SpaceError):
        validate_payload("staged", broken)
