"""The game ignores Light Rationing above 20,000 Base PP, although its staking facts still list the discount."""
import pytest

from ceres.board import project_board, project_single_plot
from ceres.building_broadcast import _work_order_costs
from ceres.harvest import project_harvest_plot
from ceres.land199_buildings import food_discount

from .vm_context import run_in_module_context


@pytest.mark.parametrize("base_pp, grain, lite, expected", [
    (20_000, 0, -0.2, -0.2),
    (20_000.5, 0, -0.2, 0),
    (40_000, -0.1, -0.2, -0.1),
    (15_000, -0.1, -0.2, -0.3),
    (None, -0.1, -0.2, -0.1),  # unknown PP: quote the higher amount
    (15_000, -0.8, -0.4, -0.99),
    (15_000, float("nan"), "x", 0),
])
def test_light_rationing_stops_above_20000_base_pp(base_pp, grain, lite, expected):
    staking = {"total_base_pp_after_cap": base_pp, "grain_food_discount": grain, "lite_food_discount": lite}
    assert food_discount(staking) == expected


@pytest.mark.parametrize("base_pp, food", [(40_000, 495), (20_000, 396)])
def test_order_food_matches_what_the_game_takes(base_pp, food):
    # 99 TBAR on a 40,000 PP Foundry was quoted at 396 Dreidak and refused; the game needs 5 each.
    staking = {"total_base_pp_after_cap": base_pp, "lite_food_discount": -0.2}
    costs = _work_order_costs("Foundry", 2, {"terrain": "Caldera"}, staking, {"symbol": "TBAR", "qty": 99})
    assert [float(row["qty"]) for row in costs if row["symbol"] == "DREIDAK"] == [food]


def test_harvest_reports_the_discount_the_game_applies():
    plot = {"deed_uid": "d", "facts": {"worksite_type": "Grain Farm", "resource": "grain"},
            "worksite_facts": {"token_symbol": "GRAIN", "resource_recipe": [], "last_action_time": "2026-12-24T00:00:00Z",
                               "hours_since_last_op": 1, "rewards_per_hour": 10, "projected_amount_received": 5},
            "staking_facts": {"total_base_pp_after_cap": 40_000, "lite_food_discount": -0.2}}
    assert project_harvest_plot(plot)["food_discount"] == 0


@pytest.mark.parametrize("base_pp, discount", [(40_000, 0), (20_000, -0.2)])
def test_board_row_and_building_show_the_discount_the_game_applies(monkeypatch, report, base_pp, discount):
    # The browser works out an order's food from building.food_discount, so it must match the server's preview.
    monkeypatch.setenv("CERES_LAND199", "1")
    plot = report["plots"][0]
    plot["facts"].update({"building_type": "tower", "structure_type": "Runology Tower", "project_type": "building_tower_2",
                          "terrain": "Plains", "status": "natural", "is_construction": False})
    plot["staking_facts"].update({"total_base_pp_after_cap": base_pp, "grain_food_discount": 0, "lite_food_discount": -0.2})
    for row in (next(r for r in project_board(report, lean=True)["plots"] if r["deed_uid"] == plot["deed_uid"]),
                project_single_plot(report, plot["deed_uid"])):
        assert row["food_discount"] == discount
        assert row["building"]["food_discount"] == discount
        assert all(card["code"] != "RATIONING_LITE" for card in row["food_discount_cards"]) or discount


def test_only_running_and_waiting_orders_block_a_staged_order():
    result = run_in_module_context(r"""
    (async () => {
      BOARD = {player: 'alice', plots: [{deed_uid: 'a', building: {queue_slots: 2}}]};
      let statuses;
      fetch = async url => ({ok: true, json: async () => String(url).includes('building-preview')
        ? {previewed: true} : {orders: statuses.map(status => ({status}))}});
      const draft = {deedUid: 'a', body: {}};
      statuses = [1, 1, 1, 2];
      if (!(await previewStagedWorkOrder(draft)).previewed) throw Error('Finished orders must not block');
      if ((await previewStagedWorkOrder(draft, {inspectFunding: true})).queueFull) throw Error('Finished orders must not fill the queue');
      statuses = [2, 3];
      const refused = await previewStagedWorkOrder(draft).then(() => '', error => error.message);
      if (refused !== 'The building queue is full.') throw Error('A full queue must block: ' + refused);
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """, check=False)
    assert result.returncode == 0, result.stderr
