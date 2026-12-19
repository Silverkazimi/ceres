""": an unsigned worksite still offers idle workers in the picker."""

from datetime import datetime, timezone

import pytest

from ceres.candidates import clear_candidate_caches, rank_candidates
from ceres.capacity import _structure_identity, potential_worker_capacity, structure_capacity_index


NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
DETAILS = {2: {"id": 2, "name": "Fixture", "color": "Gray", "rarity": 1}}


def _report(*, worksite=None, project=None, building=None, level=None, powered=0):
    facts = {
        "plot": "65-5-82", "rarity": "Epic", "status": "Natural",
        "territory": "test", "resource": "WOOD", "terrain": "Jungle",
    }
    if worksite:
        facts["worksite_type"] = worksite
    if project:
        facts["project_type"] = project
    if building:
        facts["building_type"] = building
    if level is not None:
        facts["building_level"] = level
    plot = {
        "deed_uid": "fixture", "facts": facts,
        "staking_facts": {"max_workers_allowed": powered},
        "worksite_facts": {"project_type": project} if project else {},
    }
    return {
        "plots": [plot], "workers": [],
        "cards": [{
            "asset_ref": "fixture-card", "classification": {"bucket": "unstaked_apparent"},
            "facts": {"card_detail_id": 2, "land_base_pp": 100, "level": 1, "edition": 0},
        }],
    }


def _pick(report, *, stage=None):
    clear_candidate_caches()
    return rank_candidates(
        report, "fixture", "worker", player="sample01", details_by_id=DETAILS,
        slot=0, include_terrain_penalised=True, staged_worksite_type=stage, now=NOW,
    )


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("case", ["bare_staged", "unpowered", "construction", "powered"])
def test_worksite_picker_offers_idle_card_before_signing(monkeypatch, enabled, case):
    monkeypatch.setenv("CERES_LAND199", "1" if enabled else "0")
    if case == "bare_staged":
        report, stage = _report(), "wood"
    elif case == "unpowered":
        report, stage = _report(worksite="Logging Camp", project="worksite_wood"), None
    elif case == "construction":
        report, stage = _report(worksite="Logging Camp", project="worksite_wood_construction"), None
    else:
        report, stage = _report(worksite="Logging Camp", project="worksite_wood", powered=5), None
    result = _pick(report, stage=stage)
    assert result["returned"] == result["total"] == 1
    assert result["candidates"][0]["asset_ref"] == "fixture-card"
    assert result["excluded_counts"]["capacity"] == 0


def test_bare_plot_uses_five_editor_slots(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report()
    plot = report["plots"][0]
    assert _structure_identity(plot) == (None, None)
    assert potential_worker_capacity(plot, structure_capacity_index(report)) == 5
    assert _pick(report)["returned"] == 1


def test_staged_worksite_overrides_source_building_without_mutating_snapshot(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="Runology Tower", level=1)
    assert _pick(report, stage="wood")["returned"] == 1
    assert report["plots"][0]["facts"]["building_type"] == "Runology Tower"
    assert _pick(report)["returned"] == 1  # known level keeps its building capacity


def test_known_building_capacity_unchanged(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="Runology Tower", level=1)
    assert potential_worker_capacity(report["plots"][0], structure_capacity_index(report)) == 10
    assert _pick(report)["returned"] == 1


def test_tower_capacity_respects_finished_level_and_construction(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="tower", project="building_tower_2")
    plot = report["plots"][0]
    plot["facts"]["is_construction"] = False
    assert _structure_identity(plot) == ("building:runology tower:2", "building")
    assert potential_worker_capacity(plot, structure_capacity_index(report)) == 20
    assert _pick(report)["returned"] == 1

    plot["facts"]["is_construction"] = True
    assert _structure_identity(plot) == ("building:runology tower:unknown", "building")
    assert potential_worker_capacity(plot, structure_capacity_index(report)) == 0
    assert _pick(report)["returned"] == 0


def test_unknown_building_level_exposes_unavailable_capacity(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="Runology Tower")
    result = _pick(report)
    assert result["returned"] == result["total"] == 0
    assert result["excluded_counts"]["capacity"] == 1
    capacity_notice = next(n for n in result["notices"] if n["code"] == "capacity")
    assert "capacity is unavailable" in capacity_notice["message"]


def test_capacity_exclusion_counts_entire_page_mode_pool(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="Runology Tower")
    report["cards"] = [
        {**report["cards"][0], "asset_ref": f"fixture-card-{index}"}
        for index in range(80)
    ]
    result = _pick(report)
    assert result["scoring"] == "page"
    assert result["returned"] == result["total"] == 0
    assert result["excluded_counts"]["capacity"] == 80


def test_building_reaches_twentieth_slot_and_keeps_penalised_worker(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="Runology Tower", level=2, powered=0)
    report["plots"][0]["staking_facts"]["red_biome_modifier"] = -0.5
    details = {2: {**DETAILS[2], "color": "Red"}}
    clear_candidate_caches()
    result = rank_candidates(report, "fixture", "worker", player="sample01",
                             details_by_id=details, slot=19, now=NOW)
    assert potential_worker_capacity(report["plots"][0], structure_capacity_index(report)) == 20
    assert result["target_slot_id"] == "worker:19"
    assert result["returned"] == 1
    assert result["candidates"][0]["asset_ref"] == "fixture-card"
    assert result["excluded_counts"]["capacity"] == 0
    assert result["excluded_counts"]["terrain_penalty"] == 0
    assert result["candidates"][0]["plot_impact"]["status"] == "unknown"
    assert result["candidates"][0]["net_gain"] is None


def test_worksite_still_hides_penalised_worker(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(worksite="Logging Camp", project="worksite_wood", powered=0)
    report["plots"][0]["staking_facts"]["red_biome_modifier"] = -0.5
    clear_candidate_caches()
    result = rank_candidates(report, "fixture", "worker", player="sample01",
                             details_by_id={2: {**DETAILS[2], "color": "Red"}}, slot=4, now=NOW)
    assert result["returned"] == 0
    assert result["excluded_counts"]["terrain_penalty"] == 1


def test_building_uses_level_slots_when_live_powered_count_is_lower(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _report(building="Runology Tower", level=2, powered=5)
    clear_candidate_caches()
    result = rank_candidates(report, "fixture", "worker", player="sample01",
                             details_by_id=DETAILS, slot=19, now=NOW)
    assert result["target_slot_id"] == "worker:19"
    assert result["returned"] == 1
    assert result["excluded_counts"]["capacity"] == 0
