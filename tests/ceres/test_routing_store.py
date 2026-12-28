""": one stored routing per account, changed only by small server-side operations. Plan section 7, S2 (a)-(h), on invented data only."""
import json
import threading
from decimal import Decimal

import pytest

from ceres import harvest_routing as routing
from ceres import player_space, routing_store

ACCOUNT = "fixture-owner"
ZONE_A, ZONE_B = "ZZ-TEST-1", "ZZ-TEST-2"


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """Every clock seam of the store: its own `_now` (it is the only one it reads)."""
    clock = {"t": 4_000_000_000.0}
    monkeypatch.setattr(routing_store, "_now", lambda: clock["t"])
    return clock


def sell(route_id, region=ZONE_A, symbol="IRON", percent="25", target="DEC"):
    return {"id": route_id, "kind": "sell", "source_region": region, "symbol": symbol, "destination_symbol": target, "quantity": percent}


def lp(route_id, region=ZONE_A, symbol="WOOD", source="wallet", percent="50"):
    return {"id": route_id, "kind": "liquidity", "source_region": region, "symbol": symbol, "dec_source": source, "quantity": percent}


COUNTER = iter(range(10**9))


def ops(*items):
    return [dict(item, op_id=item.get("op_id") or f"op-{next(COUNTER)}") for item in items]


def live(document):
    return {rule["id"]: rule for rule in routing_store._live(document["payload"])}


def apply(root, *items, if_match=None):
    return routing_store.apply_ops(root, ACCOUNT, ops(*items), if_match=if_match)[0]


def test_a_edits_to_different_fields_of_one_route_from_two_devices_both_stand(tmp_path):
    apply(tmp_path, {"type": "add", "rule": sell("r1")})
    apply(tmp_path, {"type": "set", "id": "r1", "field": "quantity", "value": "40", "op_id": "laptop-1"})
    document = apply(tmp_path, {"type": "set", "id": "r1", "field": "slippage", "value": "3", "op_id": "phone-1"})
    assert live(document)["r1"]["quantity"] == "40" and live(document)["r1"]["slippage"] == "3" and document["revision"] == 3


def test_b_the_same_field_the_later_save_wins(tmp_path):
    apply(tmp_path, {"type": "add", "rule": sell("r1")})
    apply(tmp_path, {"type": "set", "id": "r1", "field": "quantity", "value": "40", "op_id": "laptop-1"})
    document = apply(tmp_path, {"type": "set", "id": "r1", "field": "quantity", "value": "60", "op_id": "phone-1"})
    assert live(document)["r1"]["quantity"] == "60"


def test_c_two_devices_add_the_same_route_at_once_and_exactly_one_is_stored(tmp_path):
    results, start = {}, threading.Barrier(2)

    def device(name):
        start.wait()
        try:
            results[name] = routing_store.apply_ops(tmp_path, ACCOUNT, [{"op_id": f"{name}-add", "type": "add", "rule": sell(f"{name}-iron")}])[0]
        except routing_store.StoreRefusal as refusal:
            results[name] = refusal

    threads = [threading.Thread(target=device, args=(name,)) for name in ("laptop", "phone")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    refused = [item for item in results.values() if isinstance(item, routing_store.StoreRefusal)]
    assert len(refused) == 1 and refused[0].status == 409 and refused[0].code == "duplicate"
    stored = live(player_space.read(tmp_path, ACCOUNT, "routing"))
    assert list(stored) == [refused[0].existing_id]


def test_c2_a_change_that_would_make_a_duplicate_is_refused_and_sps_and_dec_sales_stay_two_routes(tmp_path):
    apply(tmp_path, {"type": "add", "rule": sell("dec-sale")}, {"type": "add", "rule": sell("sps-sale", target="SPS")},
          {"type": "add", "rule": lp("lp-wallet")}, {"type": "add", "rule": lp("lp-half", source="swap_half")},
          {"type": "add", "rule": sell("other-zone", region=ZONE_B)})
    with pytest.raises(routing_store.StoreRefusal) as refused:
        apply(tmp_path, {"type": "set", "id": "other-zone", "field": "source_region", "value": ZONE_A})
    assert refused.value.code == "duplicate" and refused.value.existing_id == "dec-sale"
    with pytest.raises(routing_store.StoreRefusal) as refused:
        apply(tmp_path, {"type": "set", "id": "lp-half", "field": "route_kind", "value": "lp_wallet"})
    assert refused.value.existing_id == "lp-wallet"
    assert len(live(player_space.read(tmp_path, ACCOUNT, "routing"))) == 5


def test_d_remove_against_edit_the_remove_wins_and_the_edit_gets_409(tmp_path):
    apply(tmp_path, {"type": "add", "rule": sell("r1")})
    apply(tmp_path, {"type": "remove", "id": "r1"})
    with pytest.raises(routing_store.StoreRefusal) as refused:
        apply(tmp_path, {"type": "set", "id": "r1", "field": "quantity", "value": "40"})
    assert refused.value.status == 409 and refused.value.code == "removed" and refused.value.current["revision"] == 2
    with pytest.raises(routing_store.StoreRefusal):
        apply(tmp_path, {"type": "add", "rule": sell("r1"), "op_id": "re-add"})   # a removed id never comes back
    assert live(player_space.read(tmp_path, ACCOUNT, "routing")) == {}


def test_e_a_replayed_op_id_adds_nothing(tmp_path):
    batch = [{"op_id": "retry-me", "type": "add", "rule": sell("r1")}]
    first = routing_store.apply_ops(tmp_path, ACCOUNT, batch)[0]
    again = routing_store.apply_ops(tmp_path, ACCOUNT, batch)[0]
    assert again["revision"] == first["revision"] == 1 and len(live(again)) == 1


def test_a_batch_is_all_or_nothing_and_the_server_stamps_the_time(tmp_path, frozen_clock):
    apply(tmp_path, {"type": "add", "rule": sell("r1")})
    with pytest.raises(routing_store.StoreRefusal) as refused:
        apply(tmp_path, {"type": "add", "rule": sell("r2", symbol="WOOD")}, {"type": "set", "id": "r1", "field": "quantity", "value": "250"})
    assert refused.value.op_index == 1
    document = player_space.read(tmp_path, ACCOUNT, "routing")
    assert list(live(document)) == ["r1"] and document["revision"] == 1
    assert live(document)["r1"]["updated_at"] == frozen_clock["t"] and document["saved_at"] == int(frozen_clock["t"])


def test_the_protected_wallet_dec_is_set_exactly_and_can_be_lowered(tmp_path):
    apply(tmp_path, {"type": "floor", "value": "500"})
    document = apply(tmp_path, {"type": "floor", "value": "20"})
    assert document["payload"]["protected_wallet_dec"] == "20"
    with pytest.raises(routing_store.StoreRefusal):
        apply(tmp_path, {"type": "floor", "value": "-1"})


def test_g_a_stale_etag_gets_412_and_the_preview_takes_only_stored_live_routes(tmp_path):
    first = apply(tmp_path, {"type": "add", "rule": sell("r1")}, {"type": "add", "rule": lp("r2")}, {"type": "floor", "value": "7"})
    tag = player_space.etag(first)
    rules, protected, _document = routing_store.stored_setup(tmp_path, ACCOUNT, tag, ["r1", "r2"])
    assert [rule["id"] for rule in rules] == ["r1", "r2"] and protected == "7" and "updated_at" not in rules[0]
    apply(tmp_path, {"type": "remove", "id": "r2"})
    with pytest.raises(routing_store.StoreRefusal) as stale:
        routing_store.stored_setup(tmp_path, ACCOUNT, tag, ["r1"])
    assert stale.value.status == 412
    with pytest.raises(routing_store.StoreRefusal) as stale:
        apply(tmp_path, {"type": "floor", "value": "9"}, if_match=tag)
    assert stale.value.status == 412
    tag = player_space.etag(player_space.read(tmp_path, ACCOUNT, "routing"))
    with pytest.raises(routing_store.StoreRefusal) as gone:
        routing_store.stored_setup(tmp_path, ACCOUNT, tag, ["r1", "r2"])
    assert gone.value.status == 409 and gone.value.code == "removed"


def test_h_a_merged_duplicate_prices_exactly_what_the_pair_priced(tmp_path):
    """Two stored 15% + 25% IRON sales (made before the server refused duplicates) become one 40% route at the next change. The money moved is the same:
    the same IRON leaves the region, and the merged quote equals the pair sold one after the other, as the chain executes them."""
    pair = [dict(sell("pair-a", percent="15"), quantity_mode="percent", slippage="2.5"),
            dict(sell("pair-b", percent="25"), quantity_mode="percent", slippage="2.5")]
    player_space.write(tmp_path, ACCOUNT, "routing", {"rules": pair}, if_match=None, create_only=True)
    document, merged = routing_store.apply_ops(tmp_path, ACCOUNT, [{"op_id": "any-change", "type": "floor", "value": "0"}])
    assert merged == [{"kept": "pair-a", "removed": "pair-b", "quantity": "40"}] and list(live(document)) == ["pair-a"]
    pool = routing.Pool(9, "IRON", Decimal("500000"), Decimal("40000"), Decimal("1000"), False)
    received = Decimal("1234.567")

    def plan(rules, pools):
        ledger = routing.Ledger(balances={(ZONE_A, "IRON"): received, (routing.INVENTORY, "DEC"): Decimal("0")}, harvested={(ZONE_A, "IRON"): received})
        return routing.plan_after_harvest(ledger, rules, pools, "2.5")

    before = plan(pair, {"IRON": pool})
    after = plan([live(document)["pair-a"]], {"IRON": pool})
    assert sum(Decimal(step["quantity"]) for step in before) == Decimal(after[0]["quantity"])
    first = Decimal(before[0]["quote"]["output"])
    moved = routing.Pool(9, "IRON", pool.resource + Decimal(before[0]["quantity"]), pool.dec - first, pool.shares, False)
    second = plan([pair[1]], {"IRON": moved})
    # one rounding unit (0.001 DEC) of the second quote at most: the pair's two trades each round, the merged one rounds once
    assert abs(first + Decimal(second[0]["quote"]["output"]) - Decimal(after[0]["quote"]["output"])) <= Decimal("0.001")


def test_duplicates_that_cannot_be_summed_are_kept_as_they_are(tmp_path):
    rules = [dict(sell("big-a", percent="70"), quantity_mode="percent", slippage="2.5"),
             dict(sell("big-b", percent="50"), quantity_mode="percent", slippage="2.5"),
             dict(sell("slip-a", symbol="WOOD", percent="10"), quantity_mode="percent", slippage="2.5"),
             dict(sell("slip-b", symbol="WOOD", percent="10"), quantity_mode="percent", slippage="5")]
    player_space.write(tmp_path, ACCOUNT, "routing", {"rules": rules}, if_match=None, create_only=True)
    document, merged = routing_store.apply_ops(tmp_path, ACCOUNT, [{"op_id": "any-change", "type": "floor", "value": "0"}])
    assert merged == [] and len(live(document)) == 4


def test_history_keeps_every_saved_version_the_last_ten(tmp_path, frozen_clock):
    """Owner ruling 20 Dec 2026 / rule 23: each saved version is kept, quick edits included; the last ten stay."""
    apply(tmp_path, {"type": "add", "rule": sell("r1")})
    for number in range(5):
        apply(tmp_path, {"type": "set", "id": "r1", "field": "quantity", "value": str(10 + number), "op_id": f"quick-{number}"})
    history = tmp_path / "player-space" / ACCOUNT / "history" / "routing"
    revisions = [json.loads(path.read_text())["revision"] for path in sorted(history.glob("*.json"))]
    assert revisions == [1, 2, 3, 4, 5]                                  # five quick edits: the five versions they replaced
    for number in range(20):
        frozen_clock["t"] += 1
        apply(tmp_path, {"type": "floor", "value": str(number), "op_id": f"later-{number}"})
    files = sorted(history.glob("*.json"))
    assert routing_store.HISTORY_KEEP == 10 and len(files) == 10
    assert [json.loads(path.read_text())["revision"] for path in files] == list(range(16, 26))   # the ten newest replaced versions


def test_bad_operations_never_reach_the_disk(tmp_path):
    for bad in ([], "x", [{"type": "add", "rule": sell("r1")}], [{"op_id": "same", "type": "floor", "value": "1"}] * 2,
                [{"op_id": "o1", "type": "explode"}], [{"op_id": "o2", "type": "add", "rule": {**sell("r1"), "secret": "x"}}],
                [{"op_id": "o3", "type": "add", "rule": sell("r1", percent="0")}], [{"op_id": f"o{n}", "type": "floor", "value": "1"} for n in range(51)]):
        with pytest.raises(routing_store.StoreRefusal):
            routing_store.apply_ops(tmp_path, ACCOUNT, bad)
    assert player_space.read(tmp_path, ACCOUNT, "routing") is None


def test_a_sale_without_a_named_target_is_the_same_route_as_one_for_dec():
    """ review: the server's duplicate key matches the browser's, where a sale names DEC unless it says otherwise."""
    plain = {**sell("r1"), "destination_symbol": None}
    assert routing_store.route_key(plain) == routing_store.route_key(sell("r2"))
    assert routing_store.route_key(sell("r3", target="SPS")) != routing_store.route_key(sell("r2"))


def test_entries_that_are_not_routes_are_kept_as_stored(tmp_path):
    """ review: a change never silently drops an entry it does not understand; it is skipped, not deleted."""
    first = apply(tmp_path, {"type": "add", "rule": sell("r1")})
    path = tmp_path / "player-space" / ACCOUNT / "routing.json"
    stored = json.loads(path.read_text())
    stored["payload"]["rules"].append("not-a-route")
    path.write_text(json.dumps(stored))
    after = apply(tmp_path, {"type": "floor", "value": "2", "op_id": "f"})
    assert "not-a-route" in after["payload"]["rules"] and list(live(after)) == ["r1"]
    assert first["revision"] + 1 == after["revision"]
