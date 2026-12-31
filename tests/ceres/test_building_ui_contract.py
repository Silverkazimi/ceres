"""Browser-free contract checks for Land 1.99 building actions."""

from pathlib import Path
import subprocess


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
    assert "source_region_uid: value('source') || undefined" in WORKSITE
    assert "value('dest') ? { dest_region_uid: value('dest') } : {}" in WORKSITE


def test_work_order_net_targets_round_up_the_gross_order_quantity():
    script = """
        const same = (a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw Error(JSON.stringify([a, b])); };
        same(orderYield(100), {gross: 100, tax: 10, transport: 0, net: 90});
        same(orderYield(100, {targetNet: true}), {gross: 112, tax: 11.2, transport: 0, net: 100.8});
        same(orderYield(100, {targetNet: true, transported: true}),
                         {gross: 118, tax: 11.8, transport: 5.9, net: 100.3});
        same(orderYield(2.55, {targetNet: true, transported: true}).gross, 3);
        same(orderYield(90000, {targetNet: true}).gross, 100000);
        same(orderYield(90000.01, {targetNet: true}), null);
        same(orderYield(1.05), null);
        same(orderYield(0.001, {targetNet: true}), null);
    """
    from tests.ceres.vm_context import run_in_module_context
    run_in_module_context(script, entry=ROOT / "ceres/static/order-cost.js")
