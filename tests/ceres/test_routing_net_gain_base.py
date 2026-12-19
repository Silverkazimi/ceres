"""A route percent applies to the net gain of grain, wood, stone and iron., "it must also net stone, iron and wood". The base is received after tax
minus what the same harvest consumed of that resource in that region; a net of zero or less routes nothing; the
preview and every signing step read the same base. Numbers are real harvests (2026-11-12 and 2026-11-16).
"""
from decimal import Decimal
from types import SimpleNamespace

from ceres import harvest_evidence, receipt_model
from ceres import harvest_routing as routing
from ceres import routes_harvest_routing as routing_routes

CAMDEN = "PR-MDC-12"   # stands in for Mandar Camden
PANDON = "PR-BRL-41"   # Pandon Reach
D = Decimal

# Pandon Reach harvest_all result rows, 2026-11-16 (fields the receipt model reads).
PANDON_ROWS = [
    ("GRAIN", 21875.895, 2187.59, 19688.305, 9039.626, []),
    ("GRAIN", 21940.372, 2194.037, 19746.335, 9420.242, []),
    ("GRAIN", 139394.46, 13939.446, 125455.014, 21155.77, []),
    ("WOOD", 51396.84, 5139.684, 46257.156, 25958, []),
    ("WOOD", 21.415, 2.142, 19.273, 37.769, []),
    ("STONE", 13970.596, 1397.06, 12573.536, 25958, []),
    ("STONE", 5418.084, 541.808, 4876.276, 14925.85, []),
    ("IRON", 2.142, 0.214, 1.928, 37.769, []),
    ("IRON", 2.142, 0.214, 1.928, 37.769, []),
    ("IRON", 7091.077, 709.108, 6381.969, 26347.37, []),
    ("IRON", 856.614, 85.661, 770.953, 12979, []),
    ("IRON", 915.506, 91.551, 823.955, 9247.538, []),
    ("RESEARCH", 0.857, 0.086, 0.771, 37.769,
     [{"qty": 19.469, "symbol": "WOOD"}, {"qty": 7.787, "symbol": "STONE"}, {"qty": 1.947, "symbol": "IRON"}]),
    ("SPS", 191.664, 19.166, 172.498, 17521.65,
     [{"qty": 8760.825, "symbol": "WOOD"}, {"qty": 3504.33, "symbol": "STONE"}, {"qty": 876.083, "symbol": "IRON"}]),
]


def pandon_rows():
    return [{"resource_symbol": symbol, "resource_amount": gross, "tax_amount": tax, "received_amount": received,
             "grain_eaten": eaten, "grain_rewards_eaten": 0, "dec_spent": 0, "inputs_consumed": inputs}
            for symbol, gross, tax, received, eaten, inputs in PANDON_ROWS]


def request_for(root):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=SimpleNamespace(root=root))))


def saved_harvest(root, name, members):
    """Store one reconciled harvest attempt whose members carry the verified amounts."""
    tx = (name.encode().hex() + "0" * 40)[:40]
    preview = {"preview_id": name, "preview_digest": name, "chunks": [{"operations": [], "members": [
        {"op": "harvest_all", "region_uid": region, "nonce": f"{name}-{index}", "deed_uids": []}
        for index, (region, _received, _costs) in enumerate(members)]}]}
    record = harvest_evidence.begin_attempt(root, "fixtureowner", preview, 0, f"attempt-{name}")
    stored = [{"op": "harvest_all", "region_uid": region, "deed_uids": [], "nonce": f"{name}-{index}",
               "outcome": "success", "game_state": "accepted", "error": None,
               "received_by_token": received, "costs_by_token": costs,
               "evidence": ["game_result", "regional_amounts", "regional_rewards"]}
              for index, (region, received, costs) in enumerate(members)]
    harvest_evidence.update_attempt(root, "fixtureowner", record["attempt_id"], tx_id=tx, state="reconciled", members=stored)
    return record["attempt_id"]


def sell_rule(region, symbol, percent="50"):
    return {"id": f"{region}-{symbol}", "kind": "sell", "source_region": region, "symbol": symbol,
            "destination_symbol": "DEC", "quantity_mode": "percent", "quantity": percent}


def plan(harvested, rules):
    balances = {(CAMDEN, "GRAIN"): D("19672147.641"), (PANDON, "WOOD"): D("1000000"),
                (PANDON, "STONE"): D("1000000"), (PANDON, "IRON"): D("1000000"), (PANDON, "GRAIN"): D("1000000"),
                (routing.INVENTORY, "DEC"): D("100")}
    pools = {symbol: routing.Pool(index + 1, symbol, D("3000000000"), D("20000000"), D("1000000"), False)
             for index, symbol in enumerate(("GRAIN", "WOOD", "STONE", "IRON"))}
    ledger = routing.Ledger(balances, {}, dict(harvested))
    return {step.get("rule_id", step["id"]): step for step in routing.plan_after_harvest(ledger, rules, pools, "2.5")}


def quantities(steps):
    return sorted(D(step["quantity"]) for step in steps.values() if "quantity" in step)


def test_camden_grain_routes_half_of_the_net_gain(tmp_path):
    attempt = saved_harvest(tmp_path, "nov16", [(CAMDEN, {"GRAIN": 698228.537}, {"GRAIN": 314692.456})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(CAMDEN, "GRAIN")] == D("383536.081")
    rule = sell_rule(CAMDEN, "GRAIN")
    assert routing.allocation_quantity(rule, base[(CAMDEN, "GRAIN")]) == D("191768.040")
    assert quantities(plan(base, [rule])) == [D("191768.040")]  # was 349,114.268 on the received base


def test_second_real_harvest_routes_half_of_its_net_gain(tmp_path):
    attempt = saved_harvest(tmp_path, "nov12", [(CAMDEN, {"GRAIN": 691619.335}, {"GRAIN": 309879.920})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(CAMDEN, "GRAIN")] == D("381739.415")
    assert quantities(plan(base, [sell_rule(CAMDEN, "GRAIN")])) == [D("190869.707")]


def test_receipt_model_records_wood_stone_iron_used_by_research_and_sps_plots():
    totals = receipt_model.amounts(pandon_rows())
    assert D(str(totals["received"]["WOOD"])) == D("46276.429")
    assert D(str(totals["costs"]["WOOD"])) == D("8780.294")
    assert D(str(totals["costs"]["STONE"])) == D("3512.117")
    assert D(str(totals["costs"]["IRON"])) == D("878.030")
    assert D(str(totals["received"]["GRAIN"])) == D("164889.654")
    assert D(str(totals["costs"]["GRAIN"])) == D("172704.122")


def test_wood_stone_iron_are_netted_and_negative_grain_routes_nothing(tmp_path):
    totals = receipt_model.amounts(pandon_rows())
    attempt = saved_harvest(tmp_path, "pandon", [(PANDON, totals["received"], totals["costs"])])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(PANDON, "WOOD")] == D("37496.135")
    assert base[(PANDON, "STONE")] == D("13937.695")
    assert base[(PANDON, "IRON")] == D("7102.703")
    assert base[(PANDON, "GRAIN")] == D("0")           # 164,889.654 received, 172,704.122 eaten
    assert base[(routing.INVENTORY, "SPS")] == D("172.498")  # not one of the four: received base
    steps = plan(base, [sell_rule(PANDON, symbol) for symbol in ("WOOD", "STONE", "IRON", "GRAIN")])
    assert steps[f"{PANDON}-WOOD"]["quantity"] == "18748.067"
    assert steps[f"{PANDON}-STONE"]["quantity"] == "6968.847"
    assert steps[f"{PANDON}-IRON"]["quantity"] == "3551.351"
    assert D(steps[f"{PANDON}-GRAIN"].get("quantity", "0")) == 0


def test_resource_without_consumption_routes_the_received_amount(tmp_path):
    attempt = saved_harvest(tmp_path, "plain", [(CAMDEN, {"GRAIN": 698228.537, "WOOD": 1000.5}, {"GRAIN": 314692.456})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(CAMDEN, "WOOD")] == D("1000.5")


def test_net_is_per_region_and_per_resource(tmp_path):
    attempt = saved_harvest(tmp_path, "two", [(CAMDEN, {"GRAIN": 100}, {"GRAIN": 40}),
                                              (PANDON, {"GRAIN": 50}, {"GRAIN": 80, "WOOD": 7})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(CAMDEN, "GRAIN")] == D("60")
    assert base[(PANDON, "GRAIN")] == D("0")
    assert (PANDON, "WOOD") not in base or base[(PANDON, "WOOD")] == 0


def test_dec_spent_is_not_netted(tmp_path):
    attempt = saved_harvest(tmp_path, "dec", [(CAMDEN, {"GRAIN": 100, "DEC": 5}, {"GRAIN": 10, "DEC": 3})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(routing.INVENTORY, "DEC")] == D("5")
    assert base[(CAMDEN, "GRAIN")] == D("90")


def test_net_at_or_below_zero_routes_nothing(tmp_path):
    attempt = saved_harvest(tmp_path, "even", [(CAMDEN, {"GRAIN": 300}, {"GRAIN": 300})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(CAMDEN, "GRAIN")] == 0
    steps = plan(base, [sell_rule(CAMDEN, "GRAIN", "100")])
    assert all(D(step.get("quantity", "0")) == 0 for step in steps.values())


def test_preview_and_signing_step_use_the_same_base(tmp_path):
    totals = receipt_model.amounts(pandon_rows())
    first = saved_harvest(tmp_path, "nov16", [(CAMDEN, {"GRAIN": 698228.537}, {"GRAIN": 314692.456}),
                                              (PANDON, totals["received"], totals["costs"])])
    request = request_for(tmp_path)
    preview = routing_routes._receipts(request, "fixtureowner", [first])
    signing = routing_routes._remaining_harvest(request, "fixtureowner", {"harvest_attempt_ids": [first], "steps": []})
    assert preview == signing
    rules = [sell_rule(CAMDEN, "GRAIN")] + [sell_rule(PANDON, symbol) for symbol in ("WOOD", "STONE", "IRON")]
    assert quantities(plan(preview, rules)) == quantities(plan(signing, rules))
    # After the grain sale is confirmed, what is left to route is the net gain minus that sale.
    done = {"state": "confirmed", "kind": "sell", "source_region": CAMDEN, "destination_region": routing.INVENTORY,
            "symbol": "GRAIN", "quote": {"source_symbol": "GRAIN", "input": "191768.040"}, "receipt": {"received": []}}
    left = routing_routes._remaining_harvest(request, "fixtureowner", {"harvest_attempt_ids": [first], "steps": [done]})
    assert left[(CAMDEN, "GRAIN")] == D("191768.041")


def test_region_with_net_zero_stays_a_valid_source_and_other_routes_proceed(tmp_path):
    attempt = saved_harvest(tmp_path, "mixed", [(CAMDEN, {"GRAIN": 698228.537}, {"GRAIN": 314692.456}),
                                                (PANDON, {"GRAIN": 100}, {"GRAIN": 300})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    received = base.received
    # The selection rule in preview uses received: Pandon received grain, so it stays a source although its net is 0.
    sources = {region for (region, _s), amount in received.items() if amount > routing.ZERO}
    assert sources == {CAMDEN, PANDON}
    assert base[(PANDON, "GRAIN")] == 0
    steps = plan(base, [sell_rule(CAMDEN, "GRAIN"), sell_rule(PANDON, "GRAIN")])
    assert steps[f"{CAMDEN}-GRAIN"]["quantity"] == "191768.040"
    assert D(steps[f"{PANDON}-GRAIN"].get("quantity", "0")) == 0
    # validate_rules accepts the net-0 source (it only needs the region selected and a balance).
    balances = {(CAMDEN, "GRAIN"): D("1"), (PANDON, "GRAIN"): D("1"), (routing.INVENTORY, "DEC"): D("1")}
    pool = {"GRAIN": routing.Pool(1, "GRAIN", D("3000000000"), D("20000000"), D("1000000"), False)}
    routing.validate_rules([sell_rule(CAMDEN, "GRAIN"), sell_rule(PANDON, "GRAIN")],
                           routing.Ledger(balances, {}), pool, sources)


def test_missing_costs_field_routes_the_full_received_amount(tmp_path):
    attempt = saved_harvest(tmp_path, "nocost", [(CAMDEN, {"GRAIN": 500}, {})])
    base = routing_routes._receipts(request_for(tmp_path), "fixtureowner", [attempt])
    assert base[(CAMDEN, "GRAIN")] == D("500")
