"""Rent settings of own buildings: what is read, what may be signed, and that only changed settings go out."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import routes_rent_settings as routes
from fides_land.ops import LandOpError, set_building_props_op
from praetoria.land_analysis import LandClient

NOW = {"rentable": False, "fee": 100, "min_items": 1, "max_items": 100000, "max_hours": 720}
GAME = {"building_type": "foundry", "level": 2, "is_rentable": False, "rent_percent": 0.1, "min_items_in_work_order": 1,
        "max_items_in_work_order": 100000, "max_work_order_hours": 720}


@pytest.fixture
def api(monkeypatch):
    state = SimpleNamespace(building=dict(GAME), cards=[], facts={"plot_id": 7, "building_type": "Foundry", "building_level": 2}, reads=[])

    def building(self, plot_id):
        state.reads.append(plot_id)
        if state.building == "offline" or plot_id == 8:
            raise OSError("offline")
        return state.building

    monkeypatch.setattr(LandClient, "building", building)
    monkeypatch.setattr(LandClient, "assets", lambda self, deed: SimpleNamespace(data={"status": "success", "data": {"cards": state.cards}}))
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes, "building_identity", lambda facts: (facts.get("building_type"), facts.get("building_level")))
    monkeypatch.setattr(routes, "player_for_request", lambda request, player: "sample01")
    monkeypatch.setattr(routes.client_limits, "limit", lambda request, bucket: None)
    monkeypatch.setattr("ceres.routes_op_preview._snapshot", lambda request, player: (None, {"plots": [{"deed_uid": "d7", "facts": state.facts}]}))
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    state.get = client.get
    state.preview = lambda plot_id=7, seen=NOW, **change: client.post("/api/rent-settings/preview", json={"plot_id": plot_id, "seen": seen, "settings": {**NOW, **change}})
    return state


def payload(answer):
    [[kind, body]] = answer.json()["chunks"][0]["operations"]
    assert kind == "custom_json" and body["id"] == "sm_set_building_props"
    assert body["required_posting_auths"] == ["sample01"] and body["required_auths"] == []
    return {key: value for key, value in json.loads(body["json"]).items() if key not in ("app", "n")}


def test_reading_settings_marks_an_unreadable_building(api):
    assert api.get("/api/rent-settings?plots=7,8").json() == {"settings": {"7": NOW, "8": None}}
    del api.building["max_work_order_hours"]
    assert api.get("/api/rent-settings?plots=7").json() == {"settings": {"7": None}}
    for plots in ("", "x", "0", "-1", "7,,8", ",".join(map(str, range(1, 16)))):
        assert api.get(f"/api/rent-settings?plots={plots}").status_code == 422, plots


@pytest.mark.parametrize("change, sent", [
    ({"rentable": True}, {"is_rentable": True}),
    ({"rentable": True, "fee": 50}, {"is_rentable": True, "rent_percent": "0.050"}),
    ({"fee": 0}, {"rent_percent": "0.000"}), ({"fee": 500}, {"rent_percent": "0.500"}), ({"fee": 45}, {"rent_percent": "0.045"}),
    ({"min_items": 100000}, {"min_items_in_work_order": 100000}), ({"max_items": 1}, {"max_items_in_work_order": 1}),
    ({"max_hours": 24}, {"max_work_order_hours": 24}), ({"max_hours": 8760}, {"max_work_order_hours": 8760}),
])
def test_only_the_changed_settings_of_one_building_are_signed(api, change, sent):
    answer = api.preview(**change)
    assert answer.status_code == 200 and answer.json()["key_tier"] == "Posting"
    assert payload(answer) == {"plot_ids": [7], **sent}


@pytest.mark.parametrize("change", [
    {"fee": 501}, {"fee": -1}, {"fee": 5.5}, {"fee": "5"}, {"fee": True}, {"min_items": 0}, {"min_items": 100001}, {"max_items": 0},
    {"max_items": 100001}, {"min_items": 10, "max_items": 9}, {"max_hours": 23}, {"max_hours": 8761}, {"max_hours": None}, {"rentable": 1}, {"rentable": None},
])
def test_settings_outside_the_games_limits_are_refused(api, change):
    assert api.preview(**change).status_code == 422


def test_nothing_to_change_someone_elses_building_and_an_unfinished_one(api):
    assert api.preview().status_code == 400
    assert api.preview(plot_id=9, fee=50).status_code == 422 and api.preview(plot_id=None, fee=50).status_code == 422
    assert not api.reads[1:], "another player's building is not even read"
    api.facts["is_construction"] = True
    assert api.preview(fee=50).status_code == 422


def test_settings_that_moved_meanwhile_are_shown_instead_of_signed(api):
    api.building["rent_percent"] = 0.08
    assert api.preview(fee=50).json() == {"changed": {**NOW, "fee": 80}}


def test_an_odd_stored_value_does_not_block_other_changes(api):
    api.building["max_work_order_hours"] = 9000
    odd = {**NOW, "max_hours": 9000}
    assert payload(api.preview(seen=odd, max_hours=9000, fee=50)) == {"plot_ids": [7], "rent_percent": "0.050"}


def test_delegated_workers_block_only_switching_renting_on(api):
    api.cards = [{"stake_type_uid": "STK-LND-WKR", "delegated_to": "sample01"}]
    answer = api.preview(rentable=True)
    assert answer.status_code == 409 and "delegated cards" in answer.json()["detail"]
    assert api.preview(fee=50).status_code == 200
    api.cards = [{"stake_type_uid": "STK-LND-TOT", "delegated_to": "sample01"}, {"stake_type_uid": "STK-LND-WKR", "delegated_to": None}]
    assert api.preview(rentable=True).status_code == 200
    api.cards = None
    assert api.preview(rentable=True).status_code == 502, "unknown workers are not taken as none"


def test_an_unreadable_building_and_the_off_switch(api, monkeypatch):
    api.building = "offline"
    assert api.preview(fee=50).status_code == 502
    monkeypatch.setenv("CERES_RENT_SETTINGS", "off")
    assert api.get("/api/rent-settings?plots=7").status_code == 404 and api.preview(fee=50).status_code == 404


def test_the_typical_fee_is_the_middle_of_what_others_ask(api, monkeypatch):
    monkeypatch.setattr(routes, "recent", lambda key, fetch, ttl: fetch())
    monkeypatch.setattr(LandClient, "building_candidates", lambda self, player, symbol, qty: SimpleNamespace(data=symbol))
    rows = [{"rentable": True, "owner": owner, "rent_int": fee} for owner, fee in (("sample01", 500), ("sample02", 40), ("sample03", 50), ("sample04", 90))]
    monkeypatch.setattr(routes, "candidate_rows", lambda data, symbol: [*rows, {"rentable": False, "owner": "sample05", "rent_int": 1}])
    assert api.get("/api/rent-settings/typical-fee?building=Foundry").json() == {"fee": 50}
    rows.clear()
    assert api.get("/api/rent-settings/typical-fee?building=Foundry").json() == {"fee": None}
    assert api.get("/api/rent-settings/typical-fee?building=Castle").json() == {"fee": None}


@pytest.mark.parametrize("changes", [{}, {"all_bldg": True}, {"is_rentable": 1}, {"rent_percent": 501}, {"rent_percent": "0.05"}, {"max_work_order_hours": 23}])
def test_the_operation_refuses_unknown_and_invalid_fields(changes):
    with pytest.raises(LandOpError):
        set_building_props_op(account="sample01", app="ceres/1.0.0", plot_id=7, changes=changes)
