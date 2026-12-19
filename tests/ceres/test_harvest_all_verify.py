"""Synthetic replay of the observed Land 1.99 harvest-all receipt shape."""
import copy
from types import SimpleNamespace

import fides.game_verdict as verdict_module
import pytest

from ceres import game_read, routes_harvest


TX = "a" * 40
PLAYER = "sample01"


def _row(symbol, deed, region, *, ore=False):
    row = {"deed_uid": deed, "region_number": region, "result_message": "Successful",
           "resource_symbol": symbol, "resource_amount": 100, "tax_amount": 10,
           "received_amount": 90, "grain_eaten": 2, "grain_rewards_eaten": 0,
           "dec_spent": 0, "inputs_consumed": [], "split_results": []}
    if ore:
        row["split_results"] = [
            {"resource_symbol": "IRON", "resource_amount": 60, "tax_amount": 6, "received_amount": 54},
            {"resource_symbol": "COPPER", "resource_amount": 40, "tax_amount": 4, "received_amount": 36},
        ]
    return row


def _operations():
    operations = []
    for index, rows in enumerate((
            [_row("IRON", "D-SYNTH-0", 1, ore=True), _row("ESSENCE", "D-SYNTH-1", 1)],
            [_row("HELIO", "D-SYNTH-2", 2)],
    )):
        region = f"PR-SYN-{index + 1}"
        payload = {"op": "harvest_all", "region_uid": region, "n": f"synthetic-{index}"}
        operations.append({"lookup_id": TX if index == 0 else f"{TX}-{index}",
                           "player": PLAYER, "nonce": payload["n"], "success": True,
                           "data": payload, "result": {"success": True, "result": {"success": True,
                           "data": {"success": True, "results": rows, "deeds": []}}}})
    return operations


def _verify(monkeypatch, operations):
    members = [{"op": "harvest_all", "region_uid": op["data"]["region_uid"],
                "nonce": op["nonce"], "deed_uids": []} for op in _operations()]
    record = {"attempt_id": "synthetic-attempt", "state": "submitted", "tx_id": TX, "members": members}
    writes = []
    monkeypatch.setattr(routes_harvest.evidence, "load_attempt", lambda *args: record)
    monkeypatch.setattr(routes_harvest.evidence, "update_attempt", lambda *args, **kwargs: writes.append(kwargs))
    monkeypatch.setattr(verdict_module, "game_verdict", lambda *args, **kwargs: {
        "status": "game_accepted", "evidence": {"operations": operations}})
    monkeypatch.setattr(game_read, "_get", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("optional history unavailable")))
    monkeypatch.setattr(routes_harvest, "record_verification", lambda **kwargs: None)
    monkeypatch.setattr(routes_harvest, "_reward_card_art", lambda members: None)
    monkeypatch.setattr(routes_harvest, "_aura_lab_receipt", lambda *args: [])
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        ceres_config=SimpleNamespace(root=None))))
    return routes_harvest._verify_harvest_attempt(request, PLAYER, {"attempt_id": "synthetic-attempt"}), writes


def test_two_region_harvest_reconciles_with_new_resources_and_unavailable_finds(monkeypatch):
    result, writes = _verify(monkeypatch, _operations())
    assert result["outcome"] == "success"
    assert [member["outcome"] for member in result["members"]] == ["success", "success"]
    assert [member["tx_id"] for member in result["members"]] == [TX, f"{TX}-1"]
    assert result["members"][0]["received_by_token"] == {"IRON": 54, "COPPER": 36, "ESSENCE": 90}
    assert result["members"][0]["costs_by_token"] == {"GRAIN": 4}
    assert result["members"][0]["taxes_by_token"] == {"IRON": 6, "COPPER": 4, "ESSENCE": 10}
    assert result["members"][0]["receipt"]["net"] == {"IRON": 54, "COPPER": 36, "ESSENCE": 90, "GRAIN": -4}
    assert result["members"][1]["received_by_token"] == {"HELIO": 90}
    assert all(member["receipt"]["gaps"] == ["finds_unavailable"] for member in result["members"])
    assert writes[0]["state"] == "reconciled"
    assert writes[0]["members"][0]["received_by_token"] == result["members"][0]["received_by_token"]


@pytest.mark.parametrize("corruption", ["missing_member", "wrong_tx", "wrong_account", "wrong_region", "wrong_nonce", "missing_amount", "nonboolean_success"])
def test_uncertain_member_cannot_finish_attempt(monkeypatch, corruption):
    operations = copy.deepcopy(_operations())
    if corruption == "missing_member":
        operations.pop()
    elif corruption == "wrong_tx":
        operations[1]["lookup_id"] = TX
    elif corruption == "wrong_account":
        operations[1]["player"] = "otheraccount"
    elif corruption == "wrong_region":
        operations[1]["data"]["region_uid"] = "PR-SYN-3"
    elif corruption == "wrong_nonce":
        operations[1]["nonce"] = "other-nonce"
    elif corruption == "nonboolean_success":
        operations[1]["success"] = "true"
    else:
        operations[1]["result"]["result"]["data"]["results"][0].pop("received_amount")
    result, writes = _verify(monkeypatch, operations)
    assert result["outcome"] == "pending"
    assert result["members"][1]["outcome"] == "pending"
    assert writes == []


def test_game_refusal_is_explicit_failure(monkeypatch):
    operations = _operations()
    operations[1]["success"] = False
    result, writes = _verify(monkeypatch, operations)
    assert result["outcome"] == "failed"
    assert result["members"][1]["game_state"] == "refused"
    assert result["members"][1]["outcome"] == "failed"
    assert writes[0]["state"] == "game_refused"
