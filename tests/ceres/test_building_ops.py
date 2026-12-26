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


def _stub_funding(monkeypatch, balances, *, staked=0, discount=0, foreman_cap=50_000):
    monkeypatch.setattr(routes_op_preview, "SplinterlandsClient", lambda **kwargs:
                        SimpleNamespace(balances=lambda _account: SimpleNamespace(data=balances)))
    monkeypatch.setattr(routes_op_preview, "_worksite_client", SimpleNamespace(deed_staking=lambda _deed:
        SimpleNamespace(data={"data": {"building_dec_staked": staked, "dec_stake_needed_discount": discount,
                                       "foreman_base_pp_cap": foreman_cap}})))


@pytest.mark.parametrize("workers,ready", [([], False), ([{"slot": 1, "foreman_cap": 1_000}], True)])
def test_missing_foreman_cap_requires_live_staffing_evidence(monkeypatch, workers, ready):
    report = _building_report()
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_args: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda *_args: (None, report))
    _stub_funding(monkeypatch, [{"player": "player0006", "token": "BIB", "balance": 1},
                              {"player": "player0006", "token": "DEC", "balance": 100_000}], foreman_cap=None)
    monkeypatch.setattr(capture_mod, "expand_plot", lambda *_args: report)
    monkeypatch.setattr(routes_op_preview, "load_details_by_id", dict)
    monkeypatch.setattr(routes_op_preview, "project_single_plot", lambda *_args: {
        "capacity": {"powered_slots": 5}, "workers": workers,
    })
    preview = json.loads(routes_op_preview.plot_building_preview("D-1", {
        "bldg_type": "assembly", "target_level": 1, "bib": 1,
    }, None).body)
    assert preview["construction_ready"] is ready
    assert preview["requires_foreman"] is not ready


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


def test_building_upgrade_refuses_existing_specialization():
    report = _building_report({"building_type": "mill", "building_level": 1,
                               "building_specializations": ["KARNMIX"]})
    with pytest.raises(LandOpError, match="already specializes"):
        build_building_preview(report, "D-1", account="player0006", bldg_type="mill", target_level=2,
                               specialization="KARNMIX")
    preview = build_building_preview(report, "D-1", account="player0006", bldg_type="mill", target_level=2,
                                     specialization="DREIDAK")
    assert json.loads(preview["operations"][0][1]["json"])["specialization"] == "DREIDAK"


@pytest.mark.parametrize("level, boxes", [(1, 1), (2, 3)])
def test_building_box_preview_rechecks_balance_and_replaces_materials(monkeypatch, level, boxes):
    report = _building_report({"building_type": "assembly", "building_level": 1} if level == 2 else {})
    report["plots"][0]["staking_facts"] = {"worker_count": 0, "total_construction_pp": 0}
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_args: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda *_args: (None, report))
    balances = [{"player": "player0006", "token": "BIB", "balance": boxes},
                {"player": "player0006", "token": "DEC", "balance": 45_000}]
    _stub_funding(monkeypatch, balances, staked=45_000 if level == 2 else 0, discount=-0.1)
    body = {"bldg_type": "assembly", "target_level": level, "bib": boxes}
    preview = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    payload = json.loads(preview["operations"][0][1]["json"])
    assert payload["bib"] == preview["box_cost"] == boxes
    assert preview["construction_cost"] == [] and payload["time_crystals"] == 0
    assert preview["dec_funding"]["top_up"] == (45_000 if level == 1 else 0)
    if level == 1:
        balances[1]["balance"] -= 1
        short = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
        assert short["dec_funding"]["shortfall"] == 1 and not short["dec_funding"]["ready"]
        assert short["operations"] == short["chunks"] == []
    balances[0]["balance"] -= 1
    short = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    assert not short["construction_ready"]
    assert short["chunks"] == []
    assert short["material_funding"] == [
        {"symbol": "BIB", "source": "wallet", "required": boxes, "available": boxes - 1, "shortfall": 1}
    ]


def test_standard_sawmill_blocks_signing_when_blueprint_or_regional_costs_are_short(monkeypatch):
    report = _building_report()
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_args: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda *_args: (None, report))
    balances = [{"player": "player0006", "token": "DEC", "balance": 60_000}]
    _stub_funding(monkeypatch, balances, staked=0, discount=-0.1)
    inventory = {}
    monkeypatch.setattr(routes_op_preview, "_building_region_inventory", lambda *_args: inventory)
    body = {"bldg_type": "sawmill", "target_level": 1}
    blocked = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    materials = {item["symbol"]: item for item in blocked["material_funding"]}
    assert blocked["dec_funding"]["ready"]
    assert not blocked["construction_ready"] and not blocked["operations"]
    assert materials["SAWMILL.L1"]["shortfall"] == 1
    assert len({item["symbol"] for item in materials.values() if item["source"] == "region"}) == 4
    for item in materials.values():
        if item["source"] == "region":
            inventory[item["symbol"]] = item["required"]
    balances.append({"player": "player0006", "token": "SAWMILL.L1", "balance": 1})
    ready = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    assert ready["construction_ready"] and ready["operations"]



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
    quote = build_building_preview(report, "D-1", account="player0006", bldg_type="assembly", target_level=1)
    balances = [{"player": "player0006", "token": "DEC", "balance": 100_000}]
    balances += [{"player": "player0006", "token": item["symbol"], "balance": item["qty"]}
                 for item in quote["construction_cost"] if item["type"] == "PB" and item["symbol"] != "DEC"]
    _stub_funding(monkeypatch, balances)
    inventory = {item["symbol"]: item["qty"] for item in quote["construction_cost"] if item["type"] == "LR"}
    monkeypatch.setattr(routes_op_preview, "_building_region_inventory", lambda *_args: inventory)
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
    balances[0]["balance"] = 50_000
    short = json.loads(routes_op_preview.plot_building_preview("D-1", {
        "bldg_type": "assembly", "target_level": 1,
    }, request).body)
    assert short["dec_funding"]["shortfall"] == short["dec_funding"]["construction_dec"] > 0
    assert not short["chunks"]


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
                                       bib=1, specialization="alchemy")
        self.assertEqual(op.json_payload["bib"], 1)
        self.assertEqual(op.json_payload["specialization"], "alchemy")
        op = building_construction_op("D-1", "R-1", "mill", 2, account="player0006", app=APP, bib=3)
        self.assertEqual(op.json_payload["bib"], 3)
        for level, boxes, crystals in [(1, 3, 0), (2, 1, 0), (3, 3, 0), (1, True, 0), (1, 1, 1)]:
            with self.assertRaises(LandOpError):
                building_construction_op("D-1", "R-1", "mill", level, account="player0006", app=APP,
                                         bib=boxes, time_crystals=crystals)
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

    def test_blueprint_order_uses_fractional_gross_and_wallet_destination(self):
        from decimal import Decimal
        from ceres.building_broadcast import build_work_order_preview
        from ceres.transaction_identity import app_identity

        report = {"plots": [{"deed_uid": "D-1", "facts": {
            "plot_id": 109061, "region": "PR-BRL-41", "terrain": "Tundra",
            "building_type": "Runology Tower", "building_level": 2,
        }, "staking_facts": {"grain_food_discount": -0.07}}]}
        body = {"symbol": "TOWER.L3", "qty": 1.12, "source_region_uid": "PR-CEF-65",
                "dest_region_uid": "PR-BRL-41", "time_crystals": 0}
        preview = build_work_order_preview(report, "D-1", account="player0006", action="place", body=body, app=app_identity())
        wire = json.loads(preview["operations"][0][1]["json"])
        self.assertEqual(wire["qty"], 1.12)
        self.assertEqual(wire["source_region_uid"], "PR-CEF-65")
        self.assertNotIn("dest_region_uid", wire)
        self.assertEqual({row["symbol"]: Decimal(row["qty"]) for row in preview["order_cost"]},
                         {"RESEARCH": Decimal(4480), "KARNMIX": Decimal(2240)})
        for invalid in (0.99, 1.1201, True):
            with self.assertRaises(LandOpError):
                place_work_order_op(account="player0006", app=APP, plot_id=109061, symbol="TOWER.L3", qty=invalid)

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


def test_funded_dreidak_order_can_sign_when_board_shows_previous_release(monkeypatch):
    from pathlib import Path
    from .vm_context import run_in_module_context

    report = _building_report({"building_type": "mill", "building_level": 2, "terrain": "Caldera",
                               "building_specializations": ["DREIDAK"]})
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr("ceres.routes_board.released_version", lambda: "1.11.7")
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda *_: (None, report))
    _stub_funding(monkeypatch, [])
    source, destination = "REGION-65", "REGION-41"

    def region_balance(_player, region):
        assert region == source
        return {symbol: 100_000 for symbol in ("GRAIN", "WOOD", "HELIO", "ESSENCE", "DREIDAK")}

    monkeypatch.setattr(routes_op_preview, "_building_region_inventory", region_balance)
    body = {"action": "place", "symbol": "DREIDAK", "qty": 500, "source_region_uid": source,
            "dest_region_uid": destination, "max_rent_int": 0}
    preview = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    assert preview["order_ready"] and preview["key_tier"] == "Active"
    result = run_in_module_context("const preview = " + json.dumps(preview) + ";\n" + r"""
    (async () => {
      const {account, operations, work_order_app} = preview;
      document.getElementById = id => id === 'board-version' ? {textContent:'v1.11.6'} : null;
      walletCanSignTransaction = () => true;
      const headProperties = {head_block_number:1234, head_block_id:'a'.repeat(40),
        time:new Date().toISOString().slice(0,19)};
      const options = {headProperties, reviewedWorkOrderApp:work_order_app};
      const payload = JSON.parse(operations[0][1].json);
      if (payload.qty !== 500 || payload.symbol !== 'DREIDAK' || payload.source_region_uid !== 'REGION-65'
          || payload.dest_region_uid !== 'REGION-41') throw Error('Order terms changed');
      await prepareQueueBatch(account, [operations], 'Active', {headProperties}).then(
        () => { throw Error('The previous Board release must reproduce the mismatch'); },
        error => { if (!error.message.startsWith('Active authority is only available')) throw error; });
      const [prepared] = await prepareQueueBatch(account, [operations], 'Active', options);
      validateQueueOperations(account, prepared.transaction.operations, 'Active', prepared);
      if (prepared.reviewedWorkOrderApp !== payload.app) throw Error('Queued signing lost the reviewed app identity');
      if (isActiveWorkOrder('another', operations, work_order_app)
          || isActiveWorkOrder(account, operations, 'ceres/9.9.9')) throw Error('The authority check accepted a mismatched review');
      const actionId = 'a'.repeat(32);
      await BroadcastGate.broadcast(account, operations, null, 'Active', options).then(
        () => { throw Error('Direct broadcast allowed an unregistered work order'); },
        error => { if (!error.message.includes('Review registration')) throw error; });
      const stoppedBeforeWallet = new Error('test reached the direct broadcast lock');
      withQueueSigningLock = () => Promise.reject(stoppedBeforeWallet);
      await BroadcastGate.broadcast(account, operations, null, 'Active', {...options, actionId}).then(
        () => { throw Error('The test must stop before requesting a wallet'); },
        error => { if (error !== stoppedBeforeWallet) throw error; });
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=Path(__file__).parents[2] / "ceres/static/broadcast-gate.js", check=False)
    assert result.returncode == 0, result.stderr


def test_iron_bars_order_checks_selected_region_and_wallet_before_signing(monkeypatch):
    report = _building_report({"building_type": "foundry", "building_level": 2, "terrain": "Caldera"})
    report["plots"][0]["staking_facts"] = {"grain_food_discount": -0.2}
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_op_preview, "player_for_request", lambda *_args: "player0006")
    monkeypatch.setattr(routes_op_preview, "_snapshot", lambda *_args: (None, report))
    wallet = [{"player": "player0006", "token": "TC", "balance": 0}]
    _stub_funding(monkeypatch, wallet)
    inventory = {"WOOD": 2000, "IRON": 20000, "DREIDAK": 1535}
    regions = []

    def region_balance(_player, region):
        regions.append(region)
        return inventory

    monkeypatch.setattr(routes_op_preview, "_building_region_inventory", region_balance)
    body = {"action": "place", "symbol": "IBAR", "qty": 1112, "time_crystals": 1,
            "source_region_uid": "PR-BRL-41"}
    payload = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    funding = {item["symbol"]: item for item in payload["order_funding"]}
    assert regions == ["PR-BRL-41"] and payload["source_region_uid"] == regions[0]
    assert funding["DREIDAK"] == {"symbol": "DREIDAK", "source": "region", "required": 2224,
                                  "available": 1535, "shortfall": 689}
    assert funding["TC"]["source"] == "wallet" and funding["TC"]["shortfall"] == 1
    assert not payload["order_ready"] and not payload["chunks"]

    wallet[0]["balance"] = 1
    del inventory["DREIDAK"]
    unknown = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    assert not unknown["order_ready"] and not unknown["operations"]
    assert next(item for item in unknown["order_funding"] if item["symbol"] == "DREIDAK")["shortfall"] is None

    inventory["DREIDAK"] = 2224
    ready = json.loads(routes_op_preview.plot_building_preview("D-1", body, None).body)
    assert ready["order_ready"] and ready["key_tier"] == "Active"
    assert json.loads(ready["operations"][0][1]["json"])["qty"] == 1112
