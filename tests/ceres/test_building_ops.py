import unittest
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from fides.op import requests_for_broadcast
from fides_land.ops import LandOpError, building_construction_op, claim_work_orders_op, place_work_order_op
from fides_land.render import allowlist_rules, evaluate_allowlist
from ceres import routes_op_preview
from ceres.building_broadcast import build_building_preview, build_work_order_preview
from ceres import capture as capture_mod
from ceres.config import CeresConfig
from ceres.transaction_identity import app_identity


APP = "ceres/0.0.0"


def _building_report(facts=None):
    return {"plots": [{"deed_uid": "D-1", "facts": {"region": "R-1", "terrain": "Plains", "plot_id": 123,
        "status": "natural", **(facts or {})}}]}


def test_building_preview_payload_matches_signer_and_includes_biome_cost():
    preview = build_building_preview(_building_report(), "D-1", account="player0006", bldg_type="assembly", target_level=1)
    payload = json.loads(preview["operations"][0][1]["json"])
    assert {key: value for key, value in payload.items() if key not in {"app", "n"}} == {
        "op": "building_construction", "bldg_type": "assembly", "target_level": 1,
        "region_uid": "R-1", "deed_uids": ["D-1"], "time_crystals": 0,
    }
    assert preview["construction_cost"]
    assert preview["biome"] == "Plains"


def test_building_preview_refuses_bad_level_or_specialization():
    with pytest.raises(LandOpError, match=r"current level \+ 1"):
        build_building_preview(_building_report(), "D-1", account="player0006", bldg_type="mill", target_level=2)
    with pytest.raises(LandOpError, match="cannot be specialized"):
        build_building_preview(_building_report(), "D-1", account="player0006", bldg_type="assembly", target_level=1,
                               specialization="alchemy")


@pytest.mark.parametrize("deed_tc_value", [1000, 10000, None])
def test_building_time_crystals_use_fixed_site_value(deed_tc_value):
    preview = build_building_preview(_building_report({"time_crystal_value": deed_tc_value}), "D-1", account="player0006",
                                     bldg_type="dispensary", target_level=1, time_crystals=1)
    payload = json.loads(preview["operations"][0][1]["json"])
    assert payload["time_crystals"] == 150
    assert preview["construction_time_crystals"] == 150


def test_building_upgrade_requires_current_type_and_next_level():
    report = _building_report({"building_type": "mill", "building_level": 2})
    result = build_building_preview(report, "D-1", account="player0006", bldg_type="mill", target_level=3)
    assert result["target_level"] == 3
    with pytest.raises(LandOpError, match=r"current level \+ 1"):
        build_building_preview(report, "D-1", account="player0006", bldg_type="mill", target_level=2)


def test_work_order_preview_preserves_optional_omission():
    result = build_work_order_preview(_building_report({"building_type": "mill", "building_level": 1,
                                                       "building_specializations": ["LATHEMEAL"]}), "D-1", account="player0006", action="place",
                                     body={"symbol": "LATHEMEAL", "qty": 3})
    payload = json.loads(result["operations"][0][1]["json"])
    assert payload["plot_id"] == 123 and payload["symbol"] == "LATHEMEAL" and payload["qty"] == 3
    assert result["key_tier"] == "Active"
    assert result["operations"][0][1]["required_auths"] == ["player0006"]
    assert result["operations"][0][1]["required_posting_auths"] == []
    assert not {"source_region_uid", "dest_region_uid", "max_rent_int", "max_end_date"} & payload.keys()


@pytest.mark.parametrize("kind", ["mill", "furnace"])
def test_work_order_rejects_unselected_specialty(kind):
    report = _building_report({"building_type": kind, "building_level": 2, "building_specializations": ["QUARTZ"]})
    with pytest.raises(LandOpError, match="does not specialize"):
        build_work_order_preview(report, "D-1", account="player0006", action="place",
                                 body={"symbol": "GRANITE", "qty": 1})


def test_preview_route_returns_the_signer_operation(monkeypatch, tmp_path):
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    report = _building_report()
    config = CeresConfig(root=tmp_path / ".ceres", player="player0006")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=config)))
    monkeypatch.setattr(capture_mod, "latest_snapshot", lambda _config, _player: (report, object()))
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_args: "player0006")
    response = routes_op_preview.plot_building_preview("D-1", {
        "bldg_type": "assembly", "target_level": 1,
    }, request)
    assert response.status_code == 200
    body = json.loads(response.body)
    signer_op = building_construction_op("D-1", "R-1", "assembly", 1, account="player0006", app=app_identity())
    assert body["operations"][0][1]["id"] == signer_op.operation_id
    actual = json.loads(body["operations"][0][1]["json"])
    expected = signer_op.json_payload
    actual.pop("n"); expected.pop("n")
    assert actual == expected


def test_building_preview_route_is_disabled_with_land199_switch_off(monkeypatch):
    monkeypatch.setattr("ceres.land199.active", lambda: False)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(HTTPException) as error:
        routes_op_preview.plot_building_preview("D-1", {"bldg_type":"assembly", "target_level":1}, request)
    assert error.value.status_code == 404


def test_preview_route_returns_400_for_invalid_level(monkeypatch, tmp_path):
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    report = _building_report()
    config = CeresConfig(root=tmp_path / ".ceres", player="player0006")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=config)))
    monkeypatch.setattr(capture_mod, "latest_snapshot", lambda _config, _player: (report, object()))
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_args: "player0006")
    with pytest.raises(HTTPException) as error:
        routes_op_preview.plot_building_preview("D-1", {"bldg_type": "mill", "target_level": 3}, request)
    assert error.value.status_code == 400
    assert "current level + 1" in error.value.detail


class BuildingOperationPayloadTests(unittest.TestCase):
    def test_building_construction_wire_payload_and_allowlist(self):
        op = building_construction_op("D-1", "R-1", "assembly", 2, account="player0006", app=APP)
        self.assertEqual(op.operation_id, "sm_land_operation")
        self.assertEqual({k: v for k, v in op.json_payload.items() if k not in {"n", "app"}}, {
            "op": "building_construction", "bldg_type": "assembly", "target_level": 2,
            "region_uid": "R-1", "deed_uids": ["D-1"], "time_crystals": 0,
        })
        self.assertTrue(self._allowlisted(op, "player0006"))

    def test_building_optional_fields_and_validation(self):
        op = building_construction_op("D-1", "R-1", "mill", 1, account="player0006", app=APP,
                                       bib="BIB-1", specialization="alchemy")
        self.assertEqual(op.json_payload["specialization"], "alchemy")
        with self.assertRaises(LandOpError):
            building_construction_op("D-1", "R-1", "wat", 1, account="player0006", app=APP)
        with self.assertRaises(LandOpError):
            building_construction_op("D-1", "R-1", "mill", 6, account="player0006", app=APP)
        with self.assertRaises(LandOpError):
            building_construction_op("D-1", "R-1", "dispensary", 1, account="player0006", app=APP,
                                     specialization="alchemy")

    def test_place_work_order_wire_payload_matches_game_helper(self):
        op = place_work_order_op(
            account="player0006", app=APP, plot_id=123, time_crystals=7,
            symbol="GRAIN", qty=25, source_region_uid="REGION-A",
            dest_region_uid="REGION-B", max_rent_int=120, max_end_date="2027-01-01T00:00:00.000Z",
        )
        self.assertEqual(op.operation_id, "sm_place_work_order")
        self.assertEqual(op.json_payload, {
            "plot_id": 123, "time_crystals": 7, "symbol": "GRAIN", "qty": 25,
            "source_region_uid": "REGION-A", "dest_region_uid": "REGION-B",
            "max_rent_int": 120, "max_end_date": "2027-01-01T00:00:00.000Z",
            "app": APP, "n": op.json_payload["n"],
        })
        self.assertEqual(len(op.json_payload["n"]), 10)
        self.assertTrue(self._allowlisted(op, "player0006"))

    def test_place_work_order_omits_undefined_optional_fields(self):
        op = place_work_order_op(account="player0006", app=APP, plot_id=123, symbol="GRAIN", qty=2)
        self.assertEqual(set(op.json_payload), {"plot_id", "time_crystals", "symbol", "qty", "app", "n"})

    def test_claim_work_orders_wire_payload_matches_game_helper(self):
        op = claim_work_orders_op(account="player0006", app=APP, bldg_mode="building")
        self.assertEqual(op.operation_id, "sm_claim_work_orders")
        self.assertEqual(op.json_payload, {"bldg_mode": "building", "app": APP, "n": op.json_payload["n"]})
        self.assertEqual(len(op.json_payload["n"]), 10)
        self.assertTrue(self._allowlisted(op, "player0006"))

    def test_refuses_invalid_required_work_order_fields(self):
        with self.assertRaises(LandOpError):
            place_work_order_op(account="player0006", app=APP, plot_id=0, symbol="GRAIN", qty=1)
        with self.assertRaises(LandOpError):
            claim_work_orders_op(account="player0006", app=APP, bldg_mode="")

    @staticmethod
    def _allowlisted(op, account):
        operations = requests_for_broadcast([op])
        return evaluate_allowlist({
            "header": {"allowlist": allowlist_rules(account, app=APP), "account": account},
            "waves": [{"chunks": [{"keychain_operations": operations}]}],
        })["ok"]


if __name__ == "__main__":
    unittest.main()


def test_building_tc_includes_first_clear_work_from_site_overlay():
    report = _building_report({'rarity':'common', 'time_crystal_value':1000})
    report['plots'][0]['staking_facts']={'has_completed_first_project':False}
    # Site ConfirmBuildOverlay: clearing PP + construction PP when first project is incomplete.
    result=build_building_preview(report, 'D-1', account='sample', bldg_type='dispensary', target_level=1, time_crystals=1)
    assert result['time_crystals']==300  # (1.5M clearing + 1.5M construction) / fixed 10,000.
    assert json.loads(result['operations'][0][1]['json'])['time_crystals']==300
