"""Coverage from sanitized Land 1.99 response shapes supplied for ."""
from __future__ import annotations

import json
from pathlib import Path

from ceres import harvest, resources
from ceres.harvest_routing import Pool
from ceres.land199_buildings import building_identity
from ceres.routes_wallet import regions_section

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "land199_real"


def sample(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_real_legacy_worksite_samples_keep_game_symbols_and_projects():
    expected = {
        "Grain_Farm": ("Grain Farm", "worksite_grain", "GRAIN", 1),
        "Logging_Camp": ("Logging Camp", "worksite_wood", "WOOD", 5),
        "Ore_Mine": ("Ore Mine", "worksite_iron", "IRON", 7),
        "Quarry": ("Quarry", "worksite_stone", "STONE", 6),
        "Research_Hut": ("Research Hut", "worksite_research", "RESEARCH", 3),
        "Shard_Mine": ("Shard Mine", "worksite_sps", "SPS", 2),
    }
    for suffix, (kind, project, token, resource_id) in expected.items():
        row = sample(f"worksite-{suffix}.json")
        assert (row["worksite_type"], row["project_type"], row["token_symbol"], row["resource_id"]) == (
            kind, project, token, resource_id)
        assert harvest._worksite_token(row, {}) == token


def test_real_deed_and_staking_shapes_are_tolerated_as_building_unknown():
    deed, stake = sample("deed.json"), sample("staking.json")
    assert deed["structure_type"] == "Grain Farm"
    assert deed["building_type"] is None
    assert building_identity(deed) == ("Grain Farm", None)
    assert stake["deed_status_token_boost"] == 0
    assert stake["building_dec_staked"] == 0


def test_real_nested_region_resource_balance_is_read_as_known_balance():
    balance = sample("region-resource-balance.json")
    region = {"uid": "PR-TST-1", "name": "Synthetic Region",
              "resource_balances": [balance], "grain": 4, "wood": 3, "stone": 2, "iron": 1}
    payload = {"status": "success", "data": [region]}
    wallet = regions_section(payload)[0]
    harvest_row = harvest.parse_region_balances(payload)["PR-TST-1"]
    assert wallet["balances"]["RESEARCH"] == 2.623
    assert harvest_row["balances"]["RESEARCH"] == 2.623
    assert "RESEARCH" not in wallet.get("extra", {})


def test_all_live_pool_list_symbols_are_marked_poolable_and_transferable():
    # The after snapshot's pool inventory matched the complete 32-symbol Land 1.99 registry.
    new = [resources.BY_SYMBOL[s] for s in resources.NEW_LAND199_SYMBOLS]
    assert len(new) == 32
    assert all(item.poolable for item in new)
    assert all(item.transferable for item in new)   # maintainer, 26 Dec 2026
    parsed = Pool.parse({"id": 88, "token_symbol": "COPPER", "resource_quantity": "100",
                         "dec_quantity": "25", "total_shares": "10", "is_external_resource": False})
    assert parsed.symbol == "COPPER"


def test_land_pool_fee_is_five_percent_with_dec_half_that_per_leg_in_a_two_step_swap_and_sps_half_a_percent():
    ordinary = Pool(1, "COPPER", harvest_routing_amount("1000"), harvest_routing_amount("500"),
                    harvest_routing_amount("100"))
    sps = Pool(2, "SPS", harvest_routing_amount("1000"), harvest_routing_amount("500"),
               harvest_routing_amount("100"), True)
    assert ordinary.factor(False) == harvest_routing_amount("0.95") and ordinary.factor(True) == harvest_routing_amount("0.975")
    assert sps.factor(False) == sps.factor(True) == harvest_routing_amount("0.995")


def harvest_routing_amount(value):
    from ceres.harvest_routing import amount
    return amount(value)
