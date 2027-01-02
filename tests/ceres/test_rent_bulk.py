"""Rent settings of many buildings at once: what the list reads, what may be signed, and the protection against tiny orders."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import routes_rent_settings as routes
from fides_land.ops import LandOpError, set_building_props_op
from praetoria.land_analysis import LandClient
from .test_order_screen import STATIC
from .test_rent_settings import GAME, NOW
from .vm_context import run_in_module_context


@pytest.fixture
def api(monkeypatch):
    state = SimpleNamespace(games={plot: dict(GAME) for plot in range(1, 251)}, delegated=set(), facts={})

    def building(self, plot_id):
        if state.games[plot_id] is None:
            raise OSError("offline")
        return state.games[plot_id]

    def delegated(client, deed):
        if deed == "d-offline":
            raise OSError("offline")
        return int(deed[1:]) in state.delegated

    plots = [{"deed_uid": f"d{plot}", "facts": {"plot_id": plot, "building_type": "Mill", "building_level": 2, **state.facts.get(plot, {})}} for plot in state.games]
    monkeypatch.setattr(LandClient, "building", building)
    monkeypatch.setattr(routes, "_has_delegated_workers", delegated)
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes, "building_identity", lambda facts: (facts.get("building_type"), facts.get("building_level")))
    monkeypatch.setattr(routes, "player_for_request", lambda request, player: "sample01")
    monkeypatch.setattr(routes.client_limits, "limit", lambda request, bucket: None)
    monkeypatch.setattr("ceres.routes_op_preview._snapshot", lambda request, player: (None, {"plots": plots}))
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    state.get = client.get
    state.post = lambda buildings: client.post("/api/rent-settings/bulk-preview", json={"buildings": [
        {"plot_id": plot, "seen": NOW, "settings": {**NOW, **change}} for plot, change in buildings]})
    return state


def sent(answer):
    return [{key: value for key, value in json.loads(body["json"]).items() if key not in ("app", "n")} for _kind, body in answer.json()["chunks"][0]["operations"]]


def test_a_hundred_buildings_with_the_same_change_take_one_approval(api):
    answer = api.post([(plot, {"fee": 50, "rentable": True}) for plot in range(1, 101)])
    assert answer.status_code == 200 and answer.json()["key_tier"] == "Posting" and answer.json()["approvals"] == 1
    first, second = sent(answer)
    assert first == {"plot_ids": list(range(1, 51)), "is_rentable": True, "rent_percent": "0.050"} and second["plot_ids"] == list(range(51, 101))
    assert answer.json()["plots"] == list(range(1, 101))


def test_different_changes_become_different_operations_and_further_approvals(api):
    answer = api.post([(plot, {"min_items": plot + 1}) for plot in range(1, 7)])
    assert len(sent(answer)) == 4 and answer.json()["approvals"] == 2
    assert all(set(item) == {"plot_ids", "min_items_in_work_order"} for item in sent(answer)), "only what changes is sent"


def test_nothing_is_handed_out_while_a_building_is_not_as_reviewed(api):
    api.games[2]["rent_percent"] = 0.08
    api.games[3] = None
    api.delegated = {4}
    answer = api.post([(plot, {"rentable": True}) for plot in range(1, 5)]).json()
    assert answer == {"unread": [3], "changed": {"2": {**NOW, "fee": 80}}, "delegated": [4]}
    assert sent(api.post([(4, {"fee": 50})])), "delegated workers matter only for renting out"


def test_only_own_finished_buildings_within_the_limits(api):
    assert api.post([]).status_code == 422 and api.post([(plot, {"fee": 50}) for plot in range(1, 202)]).status_code == 422
    assert api.post([(999, {"fee": 50})]).status_code == 422 and api.post([(1, {"fee": 50}), (1, {"fee": 60})]).status_code == 422
    assert api.post([(1, {"fee": 501})]).status_code == 422 and api.post([(1, {})]).status_code == 409


def test_the_list_reads_speed_and_queue_without_any_names(api):
    now = datetime.now(timezone.utc)
    def order(player, start, hours):
        begin = now + timedelta(hours=start)
        return {"player": player, "start_date": begin.isoformat(), "end_date": (begin + timedelta(hours=hours)).isoformat()}
    api.games[1].update(work_order_pp=1000, work_order_pp_discount=-0.5, max_queue_size=4, specializations=["PIE"], can_specialize=True,
        recipes=[{"level": 1, "recipes": [{"output_symbol": "PIE", "pp_required": 200}, {"output_symbol": "TACO", "pp_required": 900}]}, {"level": 3, "recipes": [{"output_symbol": "PIE", "pp_required": 9000}]}],
        work_orders=[order("sample01", -1, 5), order("stranger", 4, .5), order("stranger", -9, 2), "broken"])
    answer = api.get("/api/rent-settings?work=true&plots=1,2")
    assert answer.json()["work"]["1"] == {"item_hours": .1, "slots": 4, "orders": [{"mine": True, "hours": 5.0}, {"mine": False, "hours": .5}]}
    assert answer.json()["work"]["2"]["item_hours"] is None and "stranger" not in answer.text
    assert "work" not in api.get("/api/rent-settings?plots=1").json()
    assert api.get("/api/rent-settings?work=true&plots=" + ",".join(map(str, range(1, 51)))).status_code == 200
    assert api.get("/api/rent-settings?work=true&plots=" + ",".join(map(str, range(1, 52)))).status_code == 422


@pytest.mark.parametrize("plots", [[], [1, 1], [0], [True], list(range(1, 52))])
def test_the_operation_refuses_an_odd_list_of_buildings(plots):
    with pytest.raises(LandOpError):
        set_building_props_op(account="sample01", app="ceres/1.0.0", plot_id=plots, changes={"rent_percent": 50})


RULES = r"""
  const assert = (ok, text) => { if (!ok) throw new Error(text); };
  const now = { rentable: true, fee: 50, min_items: 1, max_items: 1000, max_hours: 720 };
  const form = more => ({ rent: '', fee: null, min: null, unit: 'items', max: null, hours: null, ...more });
"""


def rules(body):
    run_in_module_context(RULES + body, entry=STATIC / "rent-bulk.js")


def test_an_empty_field_leaves_the_setting_of_every_building_alone():
    rules(r"""
      assert(!Object.keys(newSettings(now, null, form()).changes).length, 'nothing filled in');
      assert(JSON.stringify(newSettings(now, null, form({ fee: 7.5 })).changes) === '{"fee":75}', 'only the fee');
      assert(JSON.stringify(newSettings({ ...now, fee: 75 }, null, form({ fee: 7.5, rent: 'off' })).changes) === '{"rentable":false}', 'what is already so stays out');
      const above = newSettings(now, null, form({ min: 2000 }));
      assert(above.problem && !Object.keys(above.changes).length, 'a minimum above the maximum of a building leaves it alone');
    """)


def test_hours_become_items_for_the_speed_of_each_building():
    rules(r"""
      assert(minimumFor(2, .01) === 200 && minimumFor(2, .03) === 60 && minimumFor(2, 5) === 1 && minimumFor(2, null) === null, [minimumFor(2, .01), minimumFor(2, .03)].join());
      for (const each of [.0123, .07, .4, 1.3]) assert(minimumFor(6, each) * each <= 6 + 1e-9, 'never stops an order of that length');
      const tiny = form({ min: 2, unit: 'hours' });
      assert(newSettings(now, { item_hours: .01 }, tiny).changes.min_items === 200, 'two hours of work');
      assert(!Object.keys(newSettings({ ...now, min_items: 500 }, { item_hours: .01 }, tiny).changes).length, 'a stricter limit stays');
      assert(newSettings(now, null, tiny).problem === 'Speed unknown', 'an unknown speed changes nothing');
      const work = { orders: [{ mine: true, hours: .1 }, { mine: false, hours: .1 }, { mine: false, hours: 2 }] };
      assert(tinyOrders(work, 2) === 1 && tinyOrders(null, 2) === 0, 'own orders and orders of two hours do not count');
    """)


def test_wrong_values_are_named():
    rules(r"""
      for (const wrong of [{ fee: 51 }, { fee: -1 }, { fee: 5.55 }, { fee: NaN }, { min: 0 }, { min: 1.5 }, { min: 721, unit: 'hours' }, { max: 100001 }, { min: 9, max: 8 }, { hours: 23 }, { hours: 8761 }]) assert(formProblem(form(wrong)), JSON.stringify(wrong));
      for (const right of [{}, { fee: 0 }, { fee: 50 }, { min: .5, unit: 'hours' }, { min: 8, max: 8 }, { hours: 24 }]) assert(!formProblem(form(right)), JSON.stringify(right));
    """)


def test_the_groups_are_cut_like_the_server_cuts_them():
    rules(r"""
      const groups = groupChanges([...Array.from({ length: 60 }, (_, at) => ({ plotId: 100 - at, changes: { fee: 50 } })), { plotId: 1, changes: { fee: 60 } }, { plotId: 2, changes: {} }]);
      assert(groups.map(group => group.plots.length).join() === '50,10,1' && groups[0].plots[0] === 41 && groups[0].plots[49] === 90, groups.map(group => group.plots.length).join());
    """)


def test_only_the_reviewed_changes_are_signed():
    rules(r"""
      const op = (values, more = {}) => [['custom_json', { id: 'sm_set_building_props', required_auths: [], required_posting_auths: ['alice'], json: JSON.stringify({ app: 'ceres/1.0.0', n: 'x', ...values }), ...more }]];
      const reviewed = new Map([[1, { fee: 50, rentable: true }], [2, { fee: 50, rentable: true }], [3, { min_items: 5 }]]);
      const good = { plot_ids: [1, 2], rent_percent: '0.050', is_rentable: true };
      assert(reviewedPlots(op(good), reviewed, 'alice').join() === '1,2' && reviewedPlots([...op(good), ...op({ plot_ids: [3], min_items_in_work_order: 5 })], reviewed, 'alice').length === 3, 'as reviewed');
      for (const wrong of [{ ...good, plot_ids: [1, 3] }, { ...good, plot_ids: [1, 9] }, { ...good, plot_ids: [1, 1] }, { ...good, rent_percent: '0.500' }, { ...good, max_work_order_hours: 24 }, { plot_ids: [1], rent_percent: '0.050' }, { ...good, all_bldg: true }])
        assert(reviewedPlots(op(wrong), reviewed, 'alice') === null, JSON.stringify(wrong));
      assert(!reviewedPlots(op(good, { required_auths: ['alice'] }), reviewed, 'alice') && !reviewedPlots(op(good), reviewed, 'player0007') && !reviewedPlots([], reviewed, 'alice'), 'the right account and key');
    """)
