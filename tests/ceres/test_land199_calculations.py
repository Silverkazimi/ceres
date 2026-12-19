"""Synthetic Land 1.99 switch checks for PP, swap previews, and harvest inputs."""

import pytest

from ceres.land199 import active
from ceres.board import _staking_without_status_bonus
from ceres.harvest import hourly_resource_costs, project_harvest_plot
from ceres.worksite_swap import deed_status_token_boost_for, input_requirements, projected_rate
from praetoria.land_recommend import estimate_card_pp
from praetoria.land_reallocate import build_plots


@pytest.mark.parametrize("value,expected", [(None, False), ("0", False), ("false", False), ("1", True), ("true", True), (" TRUE ", True)])
def test_switch(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("CERES_LAND199", raising=False)
    else:
        monkeypatch.setenv("CERES_LAND199", value)
    assert active() is expected


@pytest.mark.parametrize("enabled", [False, True])
def test_status_pp_and_swap(monkeypatch, enabled):
    monkeypatch.setenv("CERES_LAND199", "1" if enabled else "0")
    assert deed_status_token_boost_for("sps", "occupied") == (0.0 if enabled else 1.0)
    assert deed_status_token_boost_for("research", "magical") == (0.0 if enabled else 1.0)
    assert deed_status_token_boost_for("aura", "magical") == (0.0 if enabled else 1.0)
    assert input_requirements("sps") == (["grain", "wood", "stone"] if enabled else ["grain", "wood", "stone", "iron"])
    assert input_requirements("research") == input_requirements("sps")
    assert input_requirements("aura") == input_requirements("sps")
    assert input_requirements("iron") == ["grain"]
    rate = projected_rate("sps", total_construction_pp=100, total_boost=1, deed_status_token_boost=1, status="occupied")
    assert rate["projected_harvest_pp"] == (100 if enabled else 200)
    sf = {"deed_status_token_boost": 1, "total_boost": 1, "total_construction_pp": 100,
          "total_harvest_pp": 200, "total_work_per_hour": 20}
    adjusted = _staking_without_status_bonus(sf)
    assert adjusted["total_harvest_pp"] == (100 if enabled else 200)
    assert adjusted["total_work_per_hour"] == (10 if enabled else 20)
    assert sf["total_harvest_pp"] == 200


@pytest.mark.parametrize("enabled", [False, True])
def test_recommendation_pp(monkeypatch, enabled):
    monkeypatch.setenv("CERES_LAND199", "true" if enabled else "false")
    card = {"land_base_pp": 100, "base_pp_after_cap": 100, "terrain_boost": 0,
            "deed_rarity_boost": 0, "deed_status_token_boost": 1, "runi_boost": 0,
            "title_boost": 0, "totem_boost": 0, "card_abilities_boost": 0, "card_bloodlines_boost": 0}
    assert estimate_card_pp(card, resource="WOOD")["total_harvest_pp"] == (100 if enabled else 200)
    report = {"plots": [{"deed_uid": "synthetic", "facts": {"plot": "1-1-1", "rarity": "common", "status": "magical", "resource": "WOOD", "territory": "T"},
                         "staking_facts": {"deed_rarity_boost": 0, "deed_status_token_boost": 1, "max_workers_allowed": 5}}],
              "workers": [], "cards": [], "bonus_assets": []}
    assert build_plots(report)["synthetic"].mult == (1 if enabled else 2)


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("token", ["SPS", "AURA", "RESEARCH", "IRON"])
def test_material_costs_and_harvest_projection(monkeypatch, enabled, token):
    monkeypatch.setenv("CERES_LAND199", "1" if enabled else "0")
    recipe = [{"symbol": symbol, "qty": 1} for symbol in ("WOOD", "STONE", "IRON")]
    wf = {"token_symbol": token, "is_active": True, "is_harvesting": True,
          "last_action_time": "2026-12-15T00:00:00Z", "hours_since_last_op": 1,
          "rewards_per_hour": 1, "projected_amount_received": 1, "grain_req_per_hour": 1,
          "grain_required": 1, "wood_required": 1, "stone_required": 1, "iron_required": 1,
          "resource_recipe": recipe}
    facts = {"plot": "1-1-1", "resource": token, "tax_rate": 0.1}
    sf = {"total_base_pp_after_cap": 10}
    expected = {"WOOD": 10, "STONE": 10}
    if not enabled or token == "IRON":
        expected["IRON"] = 10
    assert hourly_resource_costs(wf, sf, facts) == expected
    projection = project_harvest_plot({"deed_uid": "synthetic", "facts": facts, "staking_facts": sf, "worksite_facts": wf})
    assert projection["costs_known"]
    assert {row["symbol"]: row["per_hour"] for row in projection["costs"] if row["symbol"] != "GRAIN"} == expected


@pytest.mark.parametrize("enabled", [False, True])
def test_harvest_accrual_rate_loses_status_bonus(monkeypatch, enabled):
    monkeypatch.setenv("CERES_LAND199", "1" if enabled else "0")
    wf = {"token_symbol": "AURA", "is_active": True, "is_harvesting": True,
          "last_action_time": "2026-12-15T00:00:00Z", "hours_since_last_op": 1,
          "rewards_per_hour": 20, "projected_amount_received": 18,
          "grain_req_per_hour": 1, "grain_required": 1, "resource_recipe": []}
    sf = {"total_base_pp_after_cap": 100, "total_construction_pp": 100,
          "total_harvest_pp": 200, "deed_status_token_boost": 1}
    plot = {"facts": {"plot": "1-1-1", "resource": "AURA", "tax_rate": 0.1},
            "staking_facts": sf, "worksite_facts": wf}
    projection = project_harvest_plot(plot)
    assert projection["gross_per_hour"] == (10 if enabled else 20)
    assert projection["net_at_anchor"] == 18
