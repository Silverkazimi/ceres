"""Browser-free contract checks for Land 1.99 building actions."""

from pathlib import Path


ROOT = Path(__file__).parents[2]
WORKSITE = (ROOT / "ceres/static/worksite.js").read_text(encoding="utf-8")


def test_upgraded_tower_keeps_mountain_research_recipe():
    from ceres.land199_buildings import building_projection

    tower = building_projection("Runology Tower", 2, "Mountain", [])
    recipe = tower["order_recipes"]["RESEARCH"]
    assert recipe["food_symbol"] == "FROXMASH"
    assert {item["symbol"]: item["qty"] for item in recipe["inputs"]} == {
        "SPARKSTONE": 1, "ESSENCE": 0.1, "TRIFOIL": 0.3,
    }


def test_building_and_work_order_controls_share_the_existing_building_view():
    for marker in (
        "data-building-preview", "data-building-sign", "data-order-cost", "data-order-sign",
        "data-claim-orders", "data-order-symbol", "data-order-qty", "data-order-source",
        "data-order-dest", "data-building-tc", "data-building-specialization",
    ):
        assert marker in WORKSITE
    assert "Review work order" not in WORKSITE


def test_preview_is_server_built_and_sign_uses_shared_gate_and_confirmation():
    assert "/building-preview" in WORKSITE
    assert "requestBroadcastThroughGate(fresh.account, chunk.operations" in WORKSITE
    assert "confirmAction({ account: fresh.account, operations: chunk.operations" in WORKSITE
    assert "fetch(playerQueryAppend('/api/op-verify')" in WORKSITE
    assert "id: 'sm_land_operation'" not in WORKSITE
    assert "id: 'sm_place_work_order'" not in WORKSITE
    assert "id: 'sm_claim_work_orders'" not in WORKSITE


def test_order_optional_regions_are_left_out_when_unset():
    assert "source_region_uid: overlay.querySelector('[data-order-source]')?.value?.trim() || undefined" in WORKSITE
    assert "dest_region_uid: overlay.querySelector('[data-order-dest]')?.value?.trim() || undefined" in WORKSITE
