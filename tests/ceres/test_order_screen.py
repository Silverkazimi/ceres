"""The New work order screen: catalogue, the game's building list, filters, sorting and routes."""
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import routes_work_orders as routes
from ceres.building_broadcast import build_rented_order_preview
from ceres.work_order_market import RentalChanged, candidate_rows, catalogue, product_group, rent_permille, rental_terms
from praetoria.land_analysis import LandClient
from .vm_context import read_entry_source, run_in_module_context

STATIC = Path(__file__).resolve().parents[2] / "ceres/static"
FIXTURES = Path(__file__).parent / "fixtures/work_orders"


def recorded(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def test_catalogue_lists_every_product_once_with_both_filters():
    products = {item["symbol"]: item for item in catalogue()}
    assert len(products) == len(catalogue()) == 75
    groups = [item["group"] for item in products.values()]
    assert {group: groups.count(group) for group in set(groups)} == {"blueprint": 40, "refined": 22, "item": 13}
    kinds = [item["type"] for item in products.values() if item["group"] == "refined"]
    assert {kind: kinds.count(kind) for kind in set(kinds)} == {"food": 7, "stone": 7, "metal": 5, "misc": 3}
    assert all(item["type"] is None for item in products.values() if item["group"] != "refined")
    assert products["TBAR"]["building"] == "Foundry" and products["TBAR"]["level"] == 2
    assert [symbol for symbol, item in products.items() if not item["orderable"]] == ["PERMIT.AL"]
    with pytest.raises(ValueError):
        product_group("NEWTHING", "LR")


def test_catalogue_names_the_inputs_every_building_needs():
    inputs = {item["symbol"]: [row["symbol"] for row in item["inputs"]] for item in catalogue()}
    assert inputs["TBAR"] == ["WOOD", "TIN"], "food depends on the building and is left out"
    assert inputs["WAGONKIT"] == ["PLANK", "IBAR"], "so does its stone"
    assert len(inputs["AURA"]) == 8


def test_catalogue_lists_every_cost_that_depends_on_the_building():
    varying = {item["symbol"]: item["varying"] for item in catalogue()}
    assert all(sets and all(costs[-1]["qty"] == sets[0][-1]["qty"] for costs in sets) for sets in varying.values()), "the food amount never varies"
    assert len(varying["TBAR"]) == 8 and all(len(costs) == 1 for costs in varying["TBAR"])
    assert [{"symbol": "SOUL", "qty": 1}, {"symbol": "ESSENCE", "qty": 0.1}, {"symbol": "PIE", "qty": 2}] in varying["RESEARCH"]
    assert [{"symbol": "HEMATITE", "qty": 350}, {"symbol": "PIE", "qty": 250}] in varying["WAGONKIT"]


def test_costs_are_known_before_a_building_is_chosen():
    run_in_module_context(SETUP + r"""
      const bar = { ...TBAR, inputs: [{ symbol: 'GRAIN', qty: 10 }], varying: [[{ symbol: 'PIE', qty: 5 }], [{ symbol: 'GRAIN', qty: 5 }]] };
      const place = (food, extra) => plot(1, { order_recipes: { TBAR: { food_symbol: food, food_required: 5, inputs: bar.inputs } }, ...extra });
      const rows = (row, plots) => orderCostRows(bar, { quantity: 10, row, plots });
      const none = rows({ GRAIN: 120, PIE: 50 }, []);
      assert(none.fixed[0].required === 100 && !none.fixed[0].short && none.own === null, 'materials');
      assert(none.covered === 1 && none.sets === 2, 'pie is enough; grain has 20 left for 50 food');
      const mine = rows({ GRAIN: 120, PIE: 50 }, [place('PIE', { food_discount: -.2 })]);
      assert(mine.own[0].symbol === 'PIE' && mine.own[0].required === 40 && !mine.own[0].short, 'the food of the own building, with its discount');
      const grain = rows({ GRAIN: 120 }, [place('GRAIN')]).own[0];
      assert(grain.required === 50 && grain.short, 'food that is also a material needs stock for both');
      assert(rows({}, [place('PIE'), place('GRAIN')]).own === null, 'own buildings with different food');
      assert(rows(undefined, []).fixed[0].held === null && !rows(undefined, []).fixed[0].short, 'unknown is no shortage');
      const [choice] = rentalChoices([{ plot_id: 9, rent_int: 50, hours: 2, region: 'RD', unit_costs: [{ symbol: 'GRAIN', qty: 10 }, { symbol: 'GRAIN', qty: 5 }] }],
        { asked: 10, source: 'RA', stock: { RA: { GRAIN: 120 } }, amountFor: () => ({ gross: 10, net: 9 }) });
      const [food] = buildingCosts(choice, bar);
      assert(food.required === 50 && food.short && food.held === 120 && choice.reason === 'Not enough Grain', 'a rented building');
    """, entry=CATALOGUE)


def test_building_list_keeps_named_fields_and_handles_no_result():
    rows = candidate_rows(recorded("candidate_refined_mine"), "TBAR")
    assert len(rows) == 1
    assert rows[0]["plot_id"] == 900001 and rows[0]["queued"] == 2 and rows[0]["queue_size"] == 4
    assert rows[0]["hours"] == 3.425 and rows[0]["finish"]
    assert candidate_rows(recorded("candidate_none"), "TBAR") == []
    assert candidate_rows(recorded("candidate_empty_region"), "TBAR") == []
    assert candidate_rows(recorded("candidate_refined_mine"), "CBAR") == []
    for broken in (None, [], {"status": "error"}, {"status": "success"}, {"status": "success", "data": {"buildings": None}}):
        with pytest.raises(ValueError):
            candidate_rows(broken, "TBAR")
    odd = recorded("candidate_refined_mine")
    odd["data"]["buildings"][0].update(duration_hours=float("nan"), queued_orders="2", min_items_in_work_order=True)
    row = candidate_rows(odd, "TBAR")[0]
    assert row["hours"] is None and row["queued"] is None and row["min_items"] is None


def test_building_list_request_asks_for_own_and_rentable_buildings(monkeypatch):
    client = LandClient()
    seen = []
    monkeypatch.setattr(client.transport, "get_json", lambda url: seen.append(urlsplit(url)))
    client.building_candidates("sample01", "TBAR", 99)
    assert seen[0].path == "/land/buildings/candidate"
    assert parse_qs(seen[0].query) == {"player": ["sample01"], "item_symbol": ["TBAR"], "quantity": ["99"],
                                       "is_include_invalid": ["1"]}


@pytest.fixture
def api(monkeypatch):
    calls = []
    payload = recorded("candidate_refined_mine")
    payload["data"]["buildings"] += recorded("candidate_refined_others")["data"]["buildings"]

    def read(self, player, symbol, quantity):
        calls.append((player, symbol, quantity))
        if symbol == "CBAR":
            raise OSError("offline")
        return SimpleNamespace(data=payload)

    monkeypatch.setattr(LandClient, "building_candidates", read)
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes, "player_for_request", lambda request, player: "player_owner")
    monkeypatch.setattr(routes.client_limits, "limit", lambda request, bucket: None)
    monkeypatch.setattr("praetoria.singleflight.recent", lambda key, fetch, ttl: fetch())
    monkeypatch.setattr("ceres.routes_harvest._balances", lambda *a, **k: ({"PR-BRL-41": {"balances": {"TIN": 5}}}, None))
    monkeypatch.setattr(routes, "_read_prices", lambda: {"TIN": .25})
    app = FastAPI()
    app.include_router(routes.router)
    return SimpleNamespace(client=TestClient(app), calls=calls)


def test_resource_prices_only_help_to_rank(monkeypatch):
    pools = [{"token_symbol": "TIN", "dec_quantity": "50", "resource_quantity": "200"}, {"token_symbol": "WOOD", "dec_quantity": "0", "resource_quantity": "9"}]
    monkeypatch.setattr(routes.FixedGetTransport, "get_json", lambda self, url: SimpleNamespace(data={"data": pools}))
    assert routes._read_prices() == {"TIN": .25}
    for broken in ({"data": None}, {"data": [{"token_symbol": "TIN"}]}, None):
        monkeypatch.setattr(routes.FixedGetTransport, "get_json", lambda self, url: SimpleNamespace(data=broken))
        assert routes._read_prices() == {}


def test_building_route_separates_own_and_rentable_buildings(api):
    assert len(api.client.get("/api/work-orders/catalogue").json()["products"]) == 75
    body = api.client.get("/api/work-orders/buildings?symbol=TBAR&qty=99").json()
    assert [row["plot_id"] for row in body["buildings"]] == [900001]
    assert len(body["rentals"]) == 5 and all(row["owner"] != "player_owner" and row["unit_costs"] for row in body["rentals"])
    assert body["stock"] == {"PR-BRL-41": {"TIN": 5}} and body["prices"] == {"TIN": .25}
    assert body["listed"] == {"rows": 6, "total": 1}  # the recorded rows are a sample; both numbers pass through as sent
    assert api.calls == [("player_owner", "TBAR", 99)] and type(api.calls[0][2]) is int


def test_stock_route_reads_every_region_and_reports_a_failed_read(api, monkeypatch):
    assert api.client.get("/api/work-orders/stock").json() == {"stock": {"PR-BRL-41": {"TIN": 5}}, "wallet": {}}
    monkeypatch.setattr("ceres.routes_op_preview._work_order_wallet_balance", lambda account: {"VOUCHER": 3.5, "DEC": None}.get)
    assert api.client.get("/api/work-orders/stock?symbol=FT").json()["wallet"] == {"VOUCHER": 3.5, "DEC": None}

    def unreadable(account):
        raise RuntimeError("down")
    monkeypatch.setattr("ceres.routes_op_preview._work_order_wallet_balance", unreadable)
    assert api.client.get("/api/work-orders/stock?symbol=TC").json()["wallet"] == {"CINDER": None}, "unknown, not zero"
    assert api.client.get("/api/work-orders/stock?symbol=TBAR").json()["wallet"] == {}, "no account input, no account read"
    monkeypatch.setattr(routes, "_regional", lambda *a, **k: None)
    assert api.client.get("/api/work-orders/stock").status_code == 502


@pytest.mark.parametrize("query,status", [("symbol=NOPE&qty=1", 422), ("symbol=PERMIT.AL&qty=1", 422), ("symbol=TBAR&qty=1.5", 422),
                                          ("symbol=TBAR&qty=0", 422), ("symbol=TBAR&qty=nan", 422), ("symbol=TBAR&qty=inf", 422),
                                          ("symbol=CBAR&qty=1", 502)])
def test_building_route_refuses_bad_orders_and_reports_a_failed_read(api, query, status):
    assert api.client.get(f"/api/work-orders/buildings?{query}").status_code == status


SETUP = r"""
  const assert = (ok, text) => { if (!ok) throw new Error(text); };
  const recipe = inputs => ({ food_symbol: 'PIE', food_required: 5, pp_required: 2000, inputs });
  const plot = (id, building, extra = {}) => ({ deed_uid: `d${id}`, plot_id: id, plot: `1-1-${id}`, region: 'RA', terrain: 'Plains',
    building: { name: 'Foundry', level: 2, queue_slots: 4, discount: 0, order_recipes: { TBAR: recipe([]) }, ...building }, ...extra });
  const plots = [plot(1), plot(2, {}, { region: 'RB', terrain: 'Swamp' }), plot(3, {}, { is_construction: true }),
    plot(4, { name: 'Mill', can_specialize: true, specializations: ['PIE'], order_recipes: { PIE: recipe([]), TACO: recipe([]) } }),
    plot(5, { name: 'Mill', can_specialize: true, order_recipes: { PIE: recipe([]), TACO: recipe([]) } })];
  const TBAR = { symbol: 'TBAR', building: 'Foundry', group: 'refined', type: 'metal', orderable: true, inputs: [], varying: [[{ symbol: 'PIE', qty: 5 }]] };
  const TACO = { symbol: 'TACO', building: 'Mill', group: 'refined', type: 'food', orderable: true };
  const PIE = { symbol: 'PIE', building: 'Mill', group: 'refined', type: 'food', orderable: true };
  const TOWER = { symbol: 'TOWER.L5', building: 'Runology Tower', group: 'blueprint', type: null, orderable: true, inputs: [], varying: [[{ symbol: 'PIE', qty: 5 }]] };
"""


def test_building_choices_explain_every_building_that_cannot_take_the_order():
    run_in_module_context(SETUP + r"""
      const offer = extra => ({ plot_id: 1, queued: 1, queue_size: 4, hours: 3, finish: '2026-12-24T16:00:00Z', ...extra });
      const reasons = (offers, extra = {}) => buildingChoices(plots, TBAR, { gross: 10, offers, ...extra }).map(choice => choice.reason);
      assert(reasons(null).join() === ',', 'an unreadable list leaves buildings selectable');
      assert(reasons([offer()])[0] === '' && reasons([offer()])[1] === 'Checking the queue…', 'missing building');
      const with2 = used => reasons([offer()], { queues: new Map([['d2', used]]) })[1];
      assert(with2(4) === 'Queue full' && with2(null) === 'Could not check the queue', 'queue reasons');
      assert(with2(1) === 'The game does not offer this building for this order', 'not offered');
      assert(reasons([offer({ queued: 4 })])[0] === 'Queue full', 'full in the list');
      for (const [limit, word] of [[{ min_items: 20 }, 'Below'], [{ max_items: 5 }, 'Above'], [{ max_hours: 2 }, 'Longer']]) {
        const [first] = buildingChoices(plots, TBAR, { gross: 10, offers: [offer(limit)] });
        assert(first.reason === '' && first.warning.startsWith(word), `${word}: renter limits only warn`);
      }
      const inputs = stock => buildingChoices([plot(1, { order_recipes: { TBAR: recipe([{ symbol: 'TIN', qty: 10 }]) } })], TBAR,
        { gross: 10, offers: [offer()], stock })[0].inputs.find(item => item.symbol === 'TIN');
      assert(inputs({ RA: { TIN: 99 } }).short && !inputs({ RA: { TIN: 100 } }).short, 'stock');
      assert(!inputs({ RA: { TIN: null } }).short && !inputs(null).short, 'unknown stock is not a shortage');
      assert(buildingChoices(plots, TACO, { gross: 1, offers: [] }).map(choice => choice.row.plot_id).join() === '5', 'specialization');
    """, entry=STATIC / "order-catalogue.js")


def rentals():
    return candidate_rows(recorded("candidate_refined_others"), "TBAR")


def test_rented_order_matches_the_shape_of_an_accepted_one():
    row = rentals()[0]
    terms = rental_terms([row], account="sample01", plot_id=row["plot_id"], quantity=100)
    preview = build_rented_order_preview("sample01", terms, symbol="TBAR", qty=100,
                                         source_region_uid="PR-BRL-41", dest_region_uid="PR-BRL-41")
    assert preview["key_tier"] == "Active"
    [[kind, operation]] = preview["operations"]
    payload = json.loads(operation["json"])
    assert kind == "custom_json" and operation["required_auths"] == ["sample01"] and operation["required_posting_auths"] == []
    assert set(payload) == {"app", "n", "plot_id", "time_crystals", "symbol", "qty", "source_region_uid", "dest_region_uid",
                            "max_rent_int", "max_end_date"}
    assert payload["max_rent_int"] == 10 and payload["time_crystals"] == 0
    assert payload["max_end_date"] == "2026-12-26T04:49:58.800Z"  # finish plus the 15 minutes the game's page allows


def test_rental_fee_is_never_understated():
    assert [rent_permille(value) for value in (0, 0.025, 0.12, 0.0251, 1)] == [0, 25, 120, 26, 1000]
    assert [rent_permille(value) for value in (None, "0.1", -0.1, 1.1, float("nan"), True)] == [None] * 6


@pytest.mark.parametrize("change,reviewed,quantity", [
    ({"plot_id": 1}, {}, 100), ({"rentable": False}, {}, 100), ({"owner": "sample01"}, {}, 100), ({"queued": 4}, {}, 100),
    ({"rent_int": 11}, {"max_rent_int": 10}, 100), ({}, {"max_rent_int": True}, 100),
    ({}, {"max_end_date": "2026-12-26T04:00:00.000Z"}, 100), ({}, {"max_end_date": "soon"}, 100),
    ({"max_items": 99}, {}, 100), ({"min_items": 101}, {}, 100), ({"max_hours": 2}, {}, 100),
    ({"rent_int": None}, {}, 100), ({"finish": None}, {}, 100), ({"unit_costs": None}, {}, 100),
])
def test_worse_or_incomplete_rental_terms_are_refused(change, reviewed, quantity):
    original = rentals()[0]
    assert rental_terms([original], account="sample01", plot_id=original["plot_id"], quantity=quantity)
    with pytest.raises(RentalChanged):
        rental_terms([{**original, **change}], account="sample01", plot_id=original["plot_id"], quantity=quantity, **reviewed)


@pytest.fixture
def review(api, monkeypatch):
    stock = {"PR-BRL-41": {"balances": {"WOOD": 1000, "TIN": 1000, "PIE": 500}}}
    monkeypatch.setattr("ceres.routes_harvest._balances", lambda *a, **k: (stock, None))
    monkeypatch.delenv("CERES_ORDER_RENTALS", raising=False)
    order = {"plot_id": rentals()[0]["plot_id"], "symbol": "TBAR", "qty": 100, "source_region_uid": "PR-BRL-41", "dest_region_uid": "PR-BRL-41"}
    return SimpleNamespace(stock=stock["PR-BRL-41"]["balances"], api=api,
                           post=lambda **change: api.client.post("/api/work-orders/rental-preview", json={**order, **change}))


def test_rental_review_hands_out_an_order_only_when_it_can_be_placed(review, monkeypatch):
    body = review.post().json()
    assert body["order_ready"] and len(body["operations"]) == 1 and len(body["chunks"]) == 1
    review.stock["TIN"] = 999
    short = review.post().json()
    assert not short["order_ready"] and short["operations"] == [] and short["chunks"] == []
    review.stock["TIN"] = None
    assert review.post().json()["operations"] == [], "unknown stock is not enough stock"
    review.stock["TIN"] = 1000
    monkeypatch.setenv("CERES_ORDER_RENTALS", "view")
    viewed = review.post().json()
    assert viewed["order_ready"] and not viewed["signing_enabled"] and viewed["operations"] == []


@pytest.mark.parametrize("change,status", [({"max_rent_int": 9}, 409), ({"plot_id": 900001}, 409), ({"plot_id": "900002"}, 409),
                                           ({"source_region_uid": "PR-ELSE-1"}, 422), ({"dest_region_uid": "PR-ELSE-1"}, 422),
                                           ({"dest_region_uid": None}, 422), ({"qty": 1.5}, 422), ({"qty": "100"}, 422),
                                           ({"symbol": "PERMIT.AL"}, 422), ({"source_region_uid": ["PR-BRL-41"]}, 422), ({"symbol": "CBAR"}, 502)])
def test_rental_review_refuses(review, change, status):
    assert review.post(**change).status_code == status


def test_rental_yield_matches_accepted_orders_and_keeps_the_minimum_net():
    run_in_module_context(r"""
      const same = (actual, expected) => { for (const [key, value] of Object.entries(expected)) if (Math.abs(actual[key] - value) > 1e-9) throw new Error(`${key}: ${actual[key]} instead of ${value}`); };
      same(orderYield(1.15, { blueprint: true, rentInt: 25 }), { tax: .115, rent: .029, net: 1.006 });
      same(orderYield(100, { rentInt: 80 }), { tax: 10, rent: 8, transport: 0, net: 82 });
      same(orderYield(353, { rentInt: 50 }), { tax: 35.3, rent: 17.65, net: 300.05 });
      for (const rentInt of [1, 25, 125, 500]) for (const blueprint of [true, false]) for (const transported of [true, false]) for (const target of [1, 2.35, 99.99, 1234]) {
        const result = orderYield(target, { targetNet: true, blueprint, transported, rentInt });
        if (!(result.net >= target)) throw new Error(`net ${result.net} below ${target}`);
        const less = orderYield(result.gross - (blueprint ? .01 : 1), { blueprint, transported, rentInt });
        if (less && less.net >= target) throw new Error(`gross ${result.gross} is more than needed`);
      }
      if (orderYield(1, { targetNet: true, rentInt: 900 })) throw new Error('nothing would be left');
    """, entry=STATIC / "order-cost.js")


def test_best_first_weighs_fee_food_bonus_and_level():
    run_in_module_context(SETUP + r"""
      const make = (id, { fee = 10, food = 5, level = 2, held = 1e6 } = {}) => rentalChoices([{ plot_id: id, level, rent_int: fee, hours: 1, start: '2026-12-24T10:00:00Z', region: 'R', unit_costs: [{ symbol: 'TIN', qty: 10 }, { symbol: 'PIE', qty: food }] }],
        { asked: 100, source: 'RA', stock: { RA: { TIN: 1e6, PIE: held } }, amountFor: rental => ({ gross: 100, net: 90 - rental.rent_int / 10 }) })[0];
      const prices = { TIN: .26, PIE: .008 };
      const order = (...choices) => arrangeChoices(choices, { prices }).shown.map(choice => choice.rental.plot_id).join();
      assert(order(make(1, { fee: 100 }), make(2)) === '2,1', 'lower fee first');
      assert(order(make(1, { fee: 70, food: 3 }), make(2, { fee: 40, food: 4 })) === '2,1', 'cheap food does not outweigh a higher fee');
      assert(order(make(1), make(2, { food: 4 })) === '2,1', 'less food decides between equal fees');
      prices.PIE = 5;
      assert(order(make(1), make(2, { fee: 50, food: 4 })) === '2,1', 'expensive food outweighs a small fee');
      assert(order(make(1), make(2, { fee: 250, food: 4 })) === '1,2', 'but not a high fee');
      delete prices.PIE;
      assert(order(make(1, { fee: 70, food: 3 }), make(2, { fee: 40 })) === '2,1', 'without all prices the fee decides');
      assert(order(make(1), make(2, { level: 3 })) === '2,1', 'higher level breaks a tie');
      assert(order(make(1, { fee: 100 }), make(2, { held: 0 })) === '1' && make(2, { held: 0 }).reason === 'Not enough Dekku Pie', 'without the food it cannot take the order');
      assert(order(make(1), make(2, { food: 0 })) === '2,1' && order() === '', 'no food and no buildings');
      const placed = (id, fee, region, home) => rentalChoices([{ plot_id: id, level: 2, rent_int: fee, hours: 1, region, unit_costs: [{ symbol: 'TIN', qty: 10 }] }],
        { asked: 100, source: 'RA', home, amountFor: rental => ({ gross: 100, net: 90 - rental.rent_int / 10 }) })[0];
      const home = new Set(['RA']);
      assert(order(placed(1, 20, 'RB', home), placed(2, 40, 'RA', home)) === '2,1', 'no transport outweighs a slightly lower fee');
      assert(order(placed(1, 20, 'RB', home), placed(2, 100, 'RA', home)) === '1,2', 'but not a much lower one');
      assert(order(placed(1, 20, 'RB'), placed(2, 40, 'RA')) === '1,2' && !placed(2, 40, 'RA').home, 'products for the account have no transport');
    """, entry=STATIC / "order-catalogue.js")


def test_food_bonus_is_named_but_not_for_blueprints():
    assert {row["food_saved"] for row in rentals()} == {0, 5, 10, 30}
    raw = json.loads(json.dumps(recorded("candidate_refined_others")).replace('"output_symbol": "TBAR"', '"output_symbol": "TOWER.L3"'))
    assert {row["food_saved"] for row in candidate_rows(raw, "TOWER.L3")} == {0}


def test_every_product_has_an_official_icon():
    symbols = [row["symbol"] for row in catalogue()]
    result = run_in_module_context(f"console.log(JSON.stringify({json.dumps(symbols)}.map(symbol => [symbol, workOrderIconHtml(symbol)])))",
                                   entry=STATIC / "harvest-state.js")
    assets = STATIC / "assets"
    listed = {row["path"]: row for row in json.loads((assets / "manifest.json").read_text(encoding="utf-8"))["assets"]} if (assets / "manifest.json").exists() else None
    icons = json.loads(result.stdout)
    assert len(icons) == len(symbols) == 75
    for symbol, html in icons:
        source = re.search(r'<img[^>]* src="([^"]+)"', html)
        assert source, f"{symbol} has no icon"
        if source[1].startswith("https://d36mxiodymuqjm.cloudfront.net/website/icons/img_blueprint_lvl-"):
            continue
        path = source[1].removeprefix("/static/assets/")
        if listed is not None:  # the public copy carries no artwork; it downloads what this list names
            assert listed[path]["source_url"].startswith("https://d36mxiodymuqjm.cloudfront.net/"), symbol
            image = (assets / path).read_bytes()
            if listed[path]["represents"].startswith("Work order item"):  # older local files carry a baked-in shadow
                assert hashlib.sha256(image).hexdigest() == listed[path]["sha256"], symbol


def test_every_input_has_a_name_and_an_icon():
    def symbols(node, key=""):
        if isinstance(node, dict):
            for name, value in node.items():
                yield from symbols(value, name)
        elif isinstance(node, list):
            for value in node:
                yield from symbols(value, key)
        elif isinstance(node, str) and re.fullmatch(r"[A-Z][A-Z0-9_.]*", node) and "symbol" in key.lower():
            yield node

    recipes = json.loads((STATIC.parent / "land199_buildings_static.json").read_text(encoding="utf-8"))
    used = sorted(set(symbols(recipes)))
    assert "CINDER" in used and len(used) > 60
    result = run_in_module_context(f"console.log(JSON.stringify({json.dumps(used)}.map(symbol => [symbol, buildingItemLabel(symbol), Boolean(workOrderIconHtml(symbol))])))",
                                   entry=STATIC / "harvest-state.js")
    bare = [symbol for symbol, name, icon in json.loads(result.stdout) if not icon or (name == symbol and symbol != "DEC")]
    assert not bare, f"no name or icon: {bare}"


def test_rental_choices_scale_time_and_inputs():
    run_in_module_context(SETUP + r"""
      const rental = { plot_id: 9, rent_int: 50, hours: 2, start: '2026-12-24T10:00:00Z', queued: 0, queue_size: 3, region: 'RD', terrain: 'Swamp', unit_costs: [{ symbol: 'TIN', qty: 10 }] };
      const [choice] = rentalChoices([rental], { asked: 100, source: 'RA', stock: { RA: { TIN: 1499 } }, amountFor: () => ({ gross: 150, net: 1 }) });
      assert(new Date(choice.finish).toISOString() === '2026-12-24T13:00:00.000Z', 'finish');
      assert(choice.inputs[0].required === 1500 && choice.inputs[0].short, 'inputs');
      assert(rentalChoices([{ ...rental, max_hours: 2 }], { asked: 100, amountFor: () => ({ gross: 150 }) })[0].reason.startsWith('Longer'), 'renter limits block a rental');
    """, entry=STATIC / "order-catalogue.js")


def signing(scenario, own=False):
    source = read_entry_source(STATIC / "order-screen.js").replace("async function signOrder() {", "globalThis.orderState = () => O; globalThis.signNow = () => signOrder(); async function signOrder() {", 1)
    source = source.replace("function render() {\n  if (!orderScreenIsOpen()) return;", "function render() {\n  return;", 1)  # there is no page to draw on
    assert "function render() {\n  return;" in source
    run_in_module_context(f"const OWN = {json.dumps(own)};" + r"""(async () => {
      const O = orderState(); const calls = []; const said = [];
      const op = (n, fee = 10) => [['custom_json', { id: 'sm_place_work_order', required_auths: ['alice'], required_posting_auths: [], json: JSON.stringify({ n, max_rent_int: fee }) }]];
      const preview = n => ({ chunks: [{ operations: op(n) }], key_tier: 'Active', account: 'alice', order_ready: true, max_rent_int: 10, max_end_date: 'E', work_order_app: 'ceres/1.2.3' });
      CURRENT_PLAYER = 'alice';
      Object.assign(O, { step: 'review', player: 'alice', net: false, quantity: 5, symbol: 'TBAR', source: 'RA', dest: 'RA', review: { preview: preview('a') },
        picked: OWN ? { row: { deed_uid: 'd7', region: 'RA' } } : { rental: { plot_id: 7, region: 'RA' } } });
      let answer = preview('b'); let status = 200; let broadcast = async () => ({ txId: 'tx' }); let verdict = { state: 'confirmed' };
      walletReady = () => true; let screenOpen = true; orderScreenIsOpen = () => screenOpen; const toasts = []; stageToast = text => toasts.push(text);
      let openRows = []; allConfirmations = () => openRows;
      fetch = async (url, options) => { calls.push(['preview', JSON.parse(options.body)]); return { ok: status === 200, status, json: async () => answer }; };
      previewStagedWorkOrder = async entry => { calls.push(['preview', entry]); if (status !== 200) throw new Error(answer.detail); return answer; };
      rememberWorkOrder = () => {}; refreshConfirmedPlot = async () => {};
      registerReview = async (...args) => { reviewKey = args[2].reviewKey; return { actionId: 'f'.repeat(32) }; }; let reviewKey = '';
      requestBroadcastThroughGate = async (...args) => { calls.push(['wallet', args[3], args[4]]); return broadcast(); };
      confirmAction = async ({ onUpdate }) => { calls.push(['confirm']); if (!verdict) { onUpdate({ state: 'pending', message: 'Looking for it…' }); return new Promise(() => {}); } return verdict; };
      const settle = () => new Promise(resolve => setTimeout(resolve, 20));
      const assert = (ok, text) => { if (!ok) throw new Error(`${text}: ${JSON.stringify([calls, O.signing])}`); };
      const steps = () => calls.map(call => call[0]).join();
    """ + scenario + r"""
    })().catch(error => { setTimeout(() => { throw error; }, 0); });""", entry=STATIC / "order-screen.js", source=source)


@pytest.mark.parametrize("scenario", [
    """await signNow(); assert(steps() === 'preview,wallet,confirm' && O.signing.done, 'confirmed');
       assert(calls[0][1].max_rent_int === 10 && calls[0][1].max_end_date === 'E', 'reviewed limits are sent');
       assert(calls[1][1] === 'Active' && calls[1][2].reviewedWorkOrderApp === 'ceres/1.2.3', 'authority');
       await signNow(); assert(steps() === 'preview,wallet,confirm', 'a sent order cannot be signed again');""",
    "status = 409; answer = { detail: 'Fee rose' }; await signNow(); assert(steps() === 'preview' && O.signing.text === 'Fee rose' && !O.review, 'worse terms need a new review');",
    "answer.chunks = [{ operations: op('b', 11) }]; await signNow(); assert(steps() === 'preview', 'different operation');",
    "answer.chunks = []; await signNow(); assert(steps() === 'preview', 'no operation');",
    "answer.key_tier = 'Posting'; await signNow(); assert(steps() === 'preview', 'wrong key');",
    "CURRENT_PLAYER = 'bob'; await signNow(); assert(steps() === '', 'another player');",
    "broadcast = async () => { throw new Error('Cancelled'); }; await signNow(); assert(steps() === 'preview,wallet' && !O.signing.sent, 'cancelled can be tried again');",
    "broadcast = async () => { throw Object.assign(new Error('?'), { ambiguousBroadcast: true }); }; verdict = null; signNow(); await settle(); assert(steps() === 'preview,wallet,confirm' && O.signing.sent && !O.signing.done, 'unknown outcome stays locked'); assert(O.signing.text === 'Looking for it. Check Harvest, Work Orders before you order again.', 'says what to do');",
    "verdict = { state: 'refused' }; await signNow(); assert(!O.signing.sent && O.signing.tone === 'danger', 'refused');",
])
def test_signing_a_rented_order(scenario):
    signing(scenario)


@pytest.mark.parametrize("scenario", [
    """await signNow(); assert(steps() === 'preview,wallet,confirm' && O.signing.done, 'confirmed');
       assert(calls[0][1].deedUid === 'd7' && calls[0][1].body.qty === 5 && calls[0][1].body.source_region_uid === 'RA', 'the order is checked again');
       assert(calls[1][1] === 'Active' && reviewKey === 'building:d7:place', 'authority');
       await signNow(); assert(steps() === 'preview,wallet,confirm', 'a sent order cannot be signed again');""",
    "status = 409; answer = { detail: 'Queue full' }; await signNow(); assert(steps() === 'preview' && O.signing.text === 'Queue full', 'full queue');",
    "answer.chunks = [{ operations: op('b', 11) }]; await signNow(); assert(steps() === 'preview' && !O.review, 'a changed order needs a new review');",
    "broadcast = async () => { throw Object.assign(new Error('?'), { ambiguousBroadcast: true }); }; verdict = null; signNow(); await settle(); assert(O.signing.sent && !O.signing.done, 'unknown outcome stays locked');",
])
def test_signing_an_order_in_an_own_building(scenario):
    signing(scenario, own=True)


@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize("scenario", [
    "const run = signNow(); screenOpen = false; await run; assert(steps() === 'preview' && !toasts.length, 'closing cancels before the wallet');",
    "registerReview = async () => { screenOpen = false; return { actionId: 'f'.repeat(32) }; }; await signNow(); assert(steps() === 'preview', 'closing while it registers');",
    "registerReview = async () => { CURRENT_PLAYER = 'bob'; return { actionId: 'f'.repeat(32) }; }; await signNow(); assert(steps() === 'preview', 'another account while it registers');",
    "broadcast = async () => { screenOpen = false; return { txId: 'tx' }; }; await signNow(); assert(steps() === 'preview,wallet,confirm' && toasts.join() === 'Work order placed. You find it in Harvest, Work Orders.', 'the result still reaches the player');",
    """openRows = [{ id: 'r1', state: 'pending', account: 'alice', operations: [['custom_json', { id: 'sm_place_work_order', json: '{"symbol":"TBAR","qty":112}' }]] }];
       await signNow(); assert(steps() === '', 'an open order blocks the next one');
       assert(openOrderText(openOrders()).includes('112 Tin Bars) is not confirmed yet'), 'and is named');
       assert(reviewActions().includes('Order anyway') && !reviewActions().includes('data-os-action="sign"'), 'the player decides');
       O.repeats.add('r1'); await signNow(); assert(steps() === 'preview,wallet,confirm', 'on purpose it works');""",
    """registerReview = async () => { openRows = [{ id: 'r2', state: 'pending', account: 'alice', operations: [['custom_json', { id: 'sm_place_work_order', json: '{}' }]] }]; return { actionId: 'f'.repeat(32) }; };
       await signNow(); assert(steps() === 'preview' && O.review && reviewActions().includes('Order anyway'), 'an order sent from another tab meanwhile');""",
    """for (const change of [{ state: 'confirmed' }, { actionMatch: true }, { account: 'bob' }, { operations: [['custom_json', { id: 'sm_stake_assets', json: '{}' }]] }]) {
         openRows = [{ id: 'r1', state: 'pending', account: 'alice', operations: [['custom_json', { id: 'sm_place_work_order', json: '{}' }]], ...change }]; assert(!openOrders().length, 'not an open order'); }""",
    """O.review.preview.order_ready = false; O.review.preview.order_funding = [{ shortfall: null }]; let html = reviewActions();
       assert(html.includes('could not be read') && html.includes('Try again') && !html.includes('do not have enough'), 'unknown stock');
       O.review.preview.order_funding = [{ shortfall: 3 }]; html = reviewActions(); assert(html.includes('do not have enough'), 'a real shortage');""",
])
def test_closing_repeating_and_unknown_stock(scenario, own):
    signing(scenario, own=own)


def test_a_raised_fee_or_later_finish_is_pointed_out():
    signing("""for (const [change, words] of [[{ rent_int: 30 }, 'raised the fee from 2.5% to 3%'], [{ finish: '2026-12-24T13:00:00Z' }, 'later than the list'], [{ rent_int: 20 }, ''], [{}, '']]) {
         O.picked = { rental: { plot_id: 7, region: 'RA', rent_int: 25 }, gross: 5, finish: Date.parse('2026-12-24T12:00:00Z') };
         answer = { ...preview('c'), building: { rent_int: 25, finish: '2026-12-24T12:05:00Z', ...change } };
         await reviewOrder(); assert(words ? O.notice.includes(words) : !O.notice, `notice: ${O.notice}`); }""")


def test_a_fee_that_changes_at_the_review_never_changes_the_reviewed_order_size():
    signing("""for (const rent of [20, 25, 30]) {
         Object.assign(O, { net: true, quantity: 100, picked: { rental: { plot_id: 7, region: 'RA', rent_int: 25 }, gross: 115, finish: null } });
         answer = { ...preview('c'), building: { rent_int: rent, finish: '2026-12-24T12:05:00Z' } };
         await reviewOrder();
         assert(O.picked.rental.rent_int === rent && orderBody().qty === 115, `size: ${orderBody().qty}`); }""")


def test_the_delivery_step_marks_regions_the_order_cannot_go_to():
    signing("""BOARD = { player: 'alice', plots: [{ region: 'RA' }, { region: 'RB' }] }; products = [{ symbol: 'TBAR', group: 'refined', inputs: [] }];
         const tries = (quantity, held, extra = {}) => { const gross = orderYield(quantity, { targetNet: true }).gross;
           Object.assign(O, { net: true, quantity, picked: { row: { region: 'RA' }, gross, inputs: [{ symbol: 'TIN', required: gross * 10, held }], ...extra } });
           const html = deliverStep().body; return `${(html.match(/data-os-dest=/g) || []).length}${html.includes('Too large') ? ' large' : ''}${html.includes('Not enough Tin') ? ' short' : ''}`; };
         assert(tries(100, 1e9) === '2', 'both regions'); assert(tries(88000, 1e9) === '1 large', 'transport would pass 100,000');
         assert(tries(100, 1150) === '1 short', 'enough for 112 bars, not for 118');""", own=True)


def test_the_delivery_step_preselects_the_region_that_saves_the_transport_fee():
    signing("""products = [{ symbol: 'TBAR', group: 'refined', inputs: [] }];
         const step = (region, plots) => { BOARD = { player: 'alice', plots }; Object.assign(O, { net: false, quantity: 100, picked: { rental: { plot_id: 7, region, rent_int: 40 }, gross: 100, inputs: [] } });
           const { text, body } = deliverStep(); return { text, first: /data-os-dest="(\\w+)"/.exec(body)[1], primary: (body.match(/ceres-btn--primary"[^>]*data-os-dest="(\\w+)"/) || [])[1] || '', saves: body.includes('you save 5%') }; };
         const built = { building: { name: 'Mill' } }, plots = [{ region: 'RA' }, { region: 'RB', ...built }, { region: 'RC' }];
         let got = step('RB', plots); assert(got.first === 'RB' && got.primary === 'RB' && got.saves && got.text.includes('free'), JSON.stringify(got));
         got = step('RC', plots); assert(got.first === 'RC' && !got.primary && got.saves, 'free, but no building there needs the product');
         got = step('RX', plots); assert(got.first === 'RB' && !got.primary && !got.saves && got.text.includes('outside your regions'), JSON.stringify(got));
         const marks = home => rentalChoices([{ plot_id: 1, region: 'RB', unit_costs: [], hours: 1 }, { plot_id: 2, region: 'RA', unit_costs: [], hours: 1 }], { asked: 1, source: 'RA', home, amountFor: () => ({ gross: 1, net: 1 }) }).map(choice => choice.home).join();
         assert(marks(usefulRegions()) === 'true,false', 'only regions with own buildings are marked');""")


def test_the_review_says_when_less_arrives_or_the_order_takes_longer():
    signing("""const review = async (rent, finish, hours = null) => {
           Object.assign(O, { net: true, quantity: 100, picked: { rental: { plot_id: 7, region: 'RA', rent_int: 25 }, gross: 115, finish, hours } });
           answer = { ...preview('c'), building: { rent_int: rent, finish: '2026-12-24T12:00:00Z' } }; await reviewOrder(); return O.notice; };
         assert((await review(60, null)).includes('Less than your minimum of 100 arrives'), 'the raised fee costs the minimum');
         assert(!(await review(26, null)).includes('Less than'), 'still enough'); assert(!(await review(25, null)), 'an unread finish is not a later one');
         O.again = { symbol: O.symbol, qty: 110, asked: 100 };
         assert((await review(25, null)) === 'Less than your minimum of 100 arrives.' && orderBody().qty === 110, `a repeated order keeps its size and says what that costs: ${O.notice}`);
         assert((await review(60, null)).includes('Less than your minimum of 100 arrives.') && orderBody().qty === 110, 'also when the fee went up');
         O.again.qty = 115; assert(!(await review(25, null)), 'the same size needs no words'); O.again = null;
         products = [{ symbol: 'TBAR', group: 'refined', inputs: [] }];
         Object.assign(O, { dest: 'RB', quantity: 100, picked: { row: { deed_uid: 'd7', region: 'RA' }, gross: 112, hours: 11.2, finish: 11.2 * 3.6e6 } });
         answer = preview('d'); await reviewOrder();
         assert(orderBody().qty === 118 && Math.abs(O.picked.finish - 11.8 * 3.6e6) < 1, 'transport makes it longer');""", own=False)


def test_a_fee_that_makes_the_order_impossible_stops_the_review():
    signing("""Object.assign(O, { net: true, quantity: 100, picked: { rental: { plot_id: 7, region: 'RA', rent_int: 950 }, gross: 115, finish: null } });
         calls.length = 0; await reviewOrder();
         assert(!calls.length && reviewStep().body.includes('too large') && !reviewStep().body.includes('sign'), 'no preview and nothing to sign');""")


def test_sorting_and_hidden_buildings():
    run_in_module_context(SETUP + r"""
      const choice = (id, extra) => ({ row: plot(id), inputs: [], reason: '', finish: null, queued: null, ...extra });
      const all = [choice(1, { finish: 30, queued: 0 }), choice(2, { reason: 'Queue full' }), choice(3, { finish: 10, queued: 2 }), choice(4, {})];
      const ids = options => arrangeChoices(all, options).shown.map(item => item.row.plot_id).join();
      assert(ids({}) === '3,1,4', ids({}));
      assert(ids({ sort: 'queue' }) === '1,3,4', 'queue');
      assert(ids({ unavailable: true }) === '3,1,4,2', 'unavailable last');
      assert(arrangeChoices(all).hidden === 1, 'hidden count');
      assert(arrangeChoices([all[1]]).shown.length === 1, 'nothing else left: show why');
      assert(ids({ regions: ['RE'] }) === '', 'region');
    """, entry=STATIC / "order-catalogue.js")


def test_text_and_spacing_follow_the_ui_standard():
    """The standard's own steps. Text below 1rem was hard to read here; the signing run (1.16.3) uses .875rem for its step names on a phone, and 2rem for its clock and amount."""
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "order-screen.css").read_text(encoding="utf-8"), flags=re.S)
    assert set(re.findall(r"font-size:\s*([^;}]+?)\s*[;}]", css)) <= {".875rem", "1rem", "1.25rem", "1.5rem", "2rem"}
    css = css.replace("gap: 5rem;", "")  # between artwork and form, as in the approved picture
    spaces = {value for rule in re.findall(r"(?:gap|padding[a-z-]*|margin[a-z-]*):\s*([^;}]+)", css) for value in rule.split()}
    signing = {".6rem", ".9rem", "1.25rem", "1.75rem"}   # the signing run's amount box and its tighter desktop form, approved with 1.16.3
    assert spaces - signing <= {"0", "auto", ".25rem", ".35rem", ".5rem", ".75rem", "1rem", "1.5rem"}
    others = {value for rule in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if ".sr-" not in rule[0]
              for part in re.findall(r"(?:gap|padding[a-z-]*|margin[a-z-]*):\s*([^;}]+)", rule[1]) for value in part.split()}
    assert not others & signing
    assert not re.search(r"#[0-9a-f]{3,8}\b(?=[^{}]*;)|rgba?\(|hsla?\(", css.replace("#order-screen-overlay", ""))


def test_building_filters_match_the_games_picker():
    run_in_module_context(SETUP + r"""
      const own = (id, terrain, region, rentable = false) => ({ row: plot(id, {}, { terrain, region }), rentable, inputs: [], reason: '', finish: id, queued: 0 });
      const rent = (id, terrain, region) => ({ rental: { plot_id: id, terrain, region, rent_int: 10 }, inputs: [], reason: '', finish: id, queued: 0 });
      const all = [own(1, 'Plains', 'RA'), own(2, 'Swamp', 'RB', true), rent(3, 'Bog', 'RB'), rent(4, 'Lake', 'RC')];
      const ids = options => arrangeChoices(all, { sort: 'soonest', ...options }).shown.map(item => (item.row || item.rental).plot_id).join();
      assert(ids({}) === '1,2,3,4', 'no filter');
      assert(ids({ regions: ['RA', 'RC'] }) === '1,4', 'several regions');
      assert(ids({ elements: ['Death'] }) === '2,3', 'both terrains of an element');
      assert(ids({ elements: ['Life', 'Water'] }) === '1,4', 'several elements');
      assert(ids({ mineOnly: true }) === '1,2' && ids({ othersOnly: true }) === '3,4', 'maintainer');
      assert(ids({ mineOnly: true, excludeRentable: true }) === '1', 'open to renters');
      const on = (state, name, value = true) => { const next = toggleOwnerFilter(state, name, value); return Object.keys(next).filter(key => next[key]).join(); };
      assert(on({ othersOnly: true }, 'mineOnly') === 'mineOnly', 'mine turns others off');
      assert(on({ mineOnly: true, excludeRentable: true }, 'othersOnly') === 'othersOnly', 'others turns both off');
      assert(on({ othersOnly: true }, 'excludeRentable') === 'mineOnly,excludeRentable', 'exclude means mine');
      assert(on({ mineOnly: true, excludeRentable: true }, 'mineOnly', false) === '', 'mine off turns exclude off');
    """, entry=STATIC / "order-catalogue.js")


def test_elements_match_the_servers_terrain_table():
    from ceres.land199_buildings import AFFINITY

    server = [[terrain, element] for terrain, (element, *_resources) in AFFINITY.items()]
    run_in_module_context(SETUP + f"""
      const server = {json.dumps(server)};
      assert(server.length === Object.values(ELEMENTS).flat().length, 'every terrain');
      for (const [terrain, element] of server) assert(elementOf(terrain) === element, terrain);
    """, entry=STATIC / "order-catalogue.js")


def test_escape_closes_an_open_list_before_the_window():
    run_in_module_context(r"""
      const heard = []; let open = false; let closed = 0;
      const frame = { classList: { add() {} }, setAttribute() {}, querySelector: () => open ? {} : null, querySelectorAll: () => [], addEventListener: (type, run, capture) => { if (type === 'keydown') heard.push([capture === true, run]); } };
      globalThis.document = { ...document, createElement: () => frame, body: { appendChild() {} } };
      buildStepScreen('x', { onClose: () => { closed += 1; }, onClick() {}, onSubmit() {}, onChange() {} });
      // The list closes itself between the two listeners.
      const press = listOpen => { let stopped = false; const event = { key: 'Escape', defaultPrevented: false, preventDefault() {}, stopPropagation() { stopped = true; } };
        open = listOpen; heard.find(([capture]) => capture)[1](event); open = false; heard.find(([capture]) => !capture)[1](event); return `${stopped},${closed}`; };
      if (press(true) !== 'true,0') throw new Error('an open list closes alone');
      if (press(false) !== 'true,1') throw new Error('then the window');
    """, entry=STATIC / "step-screen.js")


CATALOGUE = STATIC / "order-catalogue.js"


def test_item_filters_and_cards():
    run_in_module_context(SETUP + r"""
      const names = filters => filterProducts([TOWER, TBAR, PIE, TACO], filters).map(item => item.symbol).join();
      assert(names({}) === 'PIE,TACO,TBAR,TOWER.L5', names({}));
      assert(names({ groups: ['blueprint'] }) === 'TOWER.L5' && names({ types: ['food'] }) === 'PIE,TACO', 'one filter');
      assert(names({ groups: ['refined', 'blueprint'], types: ['food'] }) === 'PIE,TACO,TOWER.L5', 'a type leaves the other chosen groups alone');
      assert(names({ buildings: ['Runology Tower'] }) === 'TOWER.L5', 'a building the player does not own');
      const aura = ['AURA.L5', 'PERMIT.AL', 'AURA.L4', 'AURA.L1'].map(symbol => ({ ...TOWER, symbol }));
      const cards = itemCards([TBAR, ...aura]);
      assert(cards.map(card => `${card.name} ${card.items.length}`).join() === 'Tin Bars 1,Aura Lab 4', 'one card for each building');
      assert(cards[1].items.map(item => item.symbol).join() === 'AURA.L1,PERMIT.AL,AURA.L4,AURA.L5', 'levels in order');
      assert(buildingItemLabel('TOWER.L4') === 'Runology Tower IV', 'blueprint name');
      assert([1, 3, 5, 8, 11, 14, 20].map(cardColumns).join() === '3,3,5,4,6,7,7', 'fewer cards are larger');
    """, entry=CATALOGUE)


def test_an_order_that_grows_after_the_building_choice_is_checked_again():
    run_in_module_context(SETUP + r"""
      const start = { row: plot(1), gross: 100, hours: 10, finish: 36e6, reason: '', inputs: [{ symbol: 'TIN', required: 1000, held: 1040 }, { symbol: 'PIE', required: 500, held: null }] };
      const grown = resizedChoice(start, 105);
      assert(grown.finish === 36e6 + 1.8e6 && grown.gross === 105 && grown.reason === 'Not enough Tin', 'half an hour longer, and short of tin');
      assert(!grown.inputs[1].short && resizedChoice(start, 100) === start, 'unknown is no shortage; the same size changes nothing');
      const rented = extra => resizedChoice({ ...start, row: undefined, inputs: [], rental: { max_items: 104, ...extra } }, 105).reason;
      assert(rented().includes('maximum of 104') && rented({ max_items: 200, max_hours: 10 }).includes('limit of 10 hours') && !rented({ max_items: 105 }), 'the limits of the maintainer');
      const best = (a, b, qty = 10) => { const { held, short } = bestRegion([{ id: 'A' }, { id: 'B' }], { ...(a && { A: a }), ...(b && { B: b }) }, 'TIN', qty); return held == null ? 'open' : short ? 'red' : 'green'; };
      assert(best({}, {}) === 'red' && best({ TIN: 5 }, null) === 'open' && best({ TIN: 10 }, null) === 'green' && best({ TIN: 5 }, { TIN: 9 }) === 'red', 'colour of a level');
      const cost = row => orderCostRows(TBAR, { quantity: 1, row }).covered;
      assert(cost(undefined) === null && cost({ PIE: null }) === null && cost({}) === 0 && cost({ PIE: 5 }) === 1, 'unread food is not enough food');
    """, entry=CATALOGUE)


def test_input_regions_tell_missing_from_unknown():
    run_in_module_context(SETUP + r"""
      const inputs = [{ symbol: 'WOOD', qty: 1 }, { symbol: 'TIN', qty: 10 }];
      const [first, second, third] = sourceRegions([{ id: 'A' }, { id: 'B' }, { id: 'C' }], inputs, { A: { WOOD: 9 }, B: { WOOD: 5, TIN: 40 }, C: { WOOD: null, TIN: 10 } });
      assert(first.id === 'B' && second.id === 'C' && third.id === 'A', 'regions with every input first');
      assert(third.inputs[1].held === 0 && !third.ready, 'no entry means none');
      assert(first.enough === 4 && second.enough === null && third.enough === 0, 'how many items the stock covers');
      assert(!sourceRegions([{ id: 'A' }], inputs, { A: { WOOD: 9, TIN: 9.5 } })[0].ready, 'less than one item is missing');
      const food = [[{ symbol: 'PIE', qty: 5 }], [{ symbol: 'WOOD', qty: 2 }]];
      const only = stock => sourceRegions([{ id: 'A' }], inputs, { A: { WOOD: 9, TIN: 99, ...stock } }, food)[0];
      assert(only({ PIE: 40 }).enough === 8 && only({}).enough === 3, 'the best stocked food counts, and food that is also a material counts once');
      assert(!sourceRegions([{ id: 'A' }], inputs, { A: { WOOD: 9, TIN: 99 } }, food.slice(0, 1))[0].ready, 'no food for any building');
      assert(sourceRegions([{ id: 'X' }], inputs, { A: {} })[0].inputs.every(item => item.held === null), 'a region the answer left out is unknown');
      assert(second.inputs[0].held === null && second.ready, 'an unreadable amount is not zero');
      assert(!missingInputs(first.inputs, 4).length && missingInputs(first.inputs, 5)[0].symbol === 'TIN', 'enough for the quantity');
      assert(!missingInputs(second.inputs.slice(0, 1), 1e6).length, 'unknown is no shortage');
    """, entry=CATALOGUE)


def screen(scenario, hook="function chooseItem(symbol) {"):
    source = read_entry_source(STATIC / "order-screen.js").replace(hook, "globalThis.api = { get O() { return O; }, set products(list) { products = list; }, steps, stepNumber, buildingStep, buildingRow, orderAmount, finalAmount, orderBody, chooseItem, go }; " + hook, 1)
    run_in_module_context(SETUP + "const { O } = api;" + scenario, entry=STATIC / "order-screen.js", source=source)


def test_steps_depend_on_the_item():
    screen(r"""
      api.products = [TBAR, TOWER, { ...TBAR, symbol: 'WAGONKIT', group: 'item' }];
      const path = change => { Object.assign(O, change); return api.steps().map(step => `${api.stepNumber(step)}${step}`).join(); };
      assert(path({ symbol: '' }) === '1item,2origin,3quantity,4building,5deliver,6review', 'start');
      assert(path({ symbol: 'WAGONKIT' }) === '1item,2origin,3quantity,4building,5review', 'items are not delivered to a region');
      assert(path({ symbol: 'TOWER.L5', card: { items: [1, 2] } }) === '1item,1level,2origin,3quantity,4building,5review', 'a blueprint level belongs to step 1');
    """)


def test_a_blueprint_order_starts_with_a_minimum_of_one():
    screen(r"""
      api.products = [TBAR, TOWER];
      lastWorkOrderQuantity = () => 250;
      Object.assign(O, { quantity: 250, net: true });
      // Without a page the next step cannot be drawn; only the amount matters here.
      const chosen = symbol => { try { api.chooseItem(symbol); } catch { /* no page */ } return `${O.quantity} ${O.net}`; };
      assert(chosen('TBAR') === '250 true', 'a resource keeps the last amount');
      assert(chosen('TOWER.L3') === '1 true', 'one blueprint to receive');
      O.quantity = 3;
      assert(chosen('TOWER.L4') === '3 true', 'another level keeps what was typed');
      O.net = false;
      assert(chosen('TBAR') === '250 true', 'the last amount is back, again as a minimum');
    """)


def test_a_repeated_order_whose_building_is_gone_keeps_what_it_brought():
    screen(r"""
      api.products = [TBAR];
      const back = again => {
        Object.assign(O, { symbol: 'TBAR', quantity: 117, net: false, picked: null, dest: '', rentals: [{ plot_id: 9, region: 'RA' }],
          again: { symbol: 'TBAR', qty: 117, plotId: 9, dest_region_uid: 'RA', fee: 25, ...again } });
        try { api.go('quantity'); } catch { /* no page */ }
        return O.quantity;
      };
      const size = (rent, region, dest = 'RA') => api.finalAmount({ rental: { plot_id: 1, rent_int: rent, region } }, dest).gross;
      assert(back() === 102.37 && O.net, 'the last fee counts, and the box is ticked');
      assert(size(25, 'RA') === 117, 'the same fee gives the same order');
      assert(size(50, 'RA') === 117, 'a higher fee lowers what arrives; the order keeps its size');
      assert(size(25, 'RA', 'RB') === 117, 'transport does not change it either');
      back({ dest_region_uid: 'RB' });
      assert(size(25, 'RA', 'RB') === 117, 'the last transport counts too');
      back(); const typed = O.quantity = 50;
      try { api.go('quantity'); } catch { /* no page */ }
      assert(O.quantity === typed, 'what the player typed stays');
      assert(size(50, 'RA') > size(25, 'RA'), 'a typed minimum is met again by the size of the order');
    """)


def test_building_step_has_every_filter_and_shows_food_savings_only_where_they_exist():
    screen(r"""
      api.products = [TBAR];
      Object.assign(O, { symbol: 'TBAR', net: false, quantity: 5, source: 'RA', elements: ['Fire'], mineOnly: true });
      BOARD = { player: 'alice', plots };
      const html = api.buildingStep().body;
      for (const name of ['regions', 'elements', 'sort', 'mineOnly', 'othersOnly', 'excludeRentable', 'unavailable']) assert(html.includes(`data-os="${name}"`), name);
      assert(html.includes('value="Fire" selected') && (html.match(/ checked/g) || []).length === 1, 'chosen filters');
      const row = saved => api.buildingRow({ rental: { plot_id: 9, plot: '1-1-9', owner: 'bob', rent_int: 25, territory: 'Aurek' }, inputs: [], gross: 5, saved, finish: null, queued: 0, slots: 4, reason: '' }, 0);
      assert(!row(0).includes('food') && row(20).includes('−20% food'), 'food');
      assert(row(0).split('<td').length === row(20).split('<td').length && row(0).includes('2.5%'), 'no column for it');
    """)


def test_order_fields_and_amounts():
    screen(r"""
      api.products = [TBAR, TOWER];
      Object.assign(O, { symbol: 'TBAR', net: false, quantity: 112, source: 'RA', dest: 'RB', picked: { row: { region: 'RA' } } });
      assert(JSON.stringify(api.orderBody()) === '{"symbol":"TBAR","qty":112,"source_region_uid":"RA","dest_region_uid":"RB"}', 'refined');
      const net = (choice, dest) => api.finalAmount(choice, dest).net;
      assert(net({ row: { region: 'RA' } }, 'RA') === 100.8 && net({ row: { region: 'RA' } }, 'RB') === 95.2, 'transport');
      assert(Math.abs(net({ rental: { region: 'RA', rent_int: 70 } }, 'RA') - 92.96) < 1e-9, 'rental fee');
      Object.assign(O, { symbol: 'TOWER.L5', quantity: 1 });
      assert(!('dest_region_uid' in api.orderBody()) && net({ row: { region: 'RA' } }, '') === .9, 'a blueprint has no delivery');
      Object.assign(O, { symbol: 'TBAR', net: true, quantity: 100, dest: 'RA' });
      const size = (picked, dest) => { Object.assign(O, { picked, dest }); return `${api.orderBody().qty} ${api.finalAmount(picked).net >= 100}`; };
      assert(size({ row: { region: 'RA' } }, 'RA') === '112 true' && size({ row: { region: 'RA' } }, 'RB') === '118 true', 'the tax and transport raise the order');
      assert(size({ rental: { region: 'RA', rent_int: 70 } }, 'RA') === '121 true', 'so does the rental fee');
      O.quantity = NaN; assert(api.orderAmount() === null, 'no number');
    """)


def test_what_is_signed_is_the_list_on_the_screen_and_nothing_running_is_ticked_again():
    source = read_entry_source(STATIC / "order-screen.js")
    hook = "async function signMany() {"
    assert source.count(hook) == 1
    source = source.replace(hook, "globalThis.api = { O: () => O, planRepeats, chosenOrders, rememberMove, repeatResults, signMany, planRest }; " + hook, 1)
    run_in_module_context(SETUP + r"""(async () => {
      let clock = Date.parse('2027-01-02T12:00:00Z'); serverNowMs = () => clock; CURRENT_PLAYER = 'alice'; BOARD = { player: 'alice', plots };
      const offer = (id, more = {}) => ({ plot_id: id, region: 'RA', maintainer: `o${id}`, plot: `1-1-${id}`, start: new Date(clock).toISOString(), unit_hours: .1, queued: 0, queue_size: 4, min_items: 1, max_items: 1e5, max_hours: 720,
        rentable: true, rent_int: 20, unit_costs: [{ type: 'LR', symbol: 'TIN', qty: 1 }], ...more });
      const past = (id, more = {}) => ({ id: 100 - id, plot_id: id, symbol: 'TBAR', qty: 100, dest: 'RA', to_region: true, own: false, maintainer: `o${id}`, rent_int: 20, open: 0, offers: [offer(id)], ...more });
      const O = api.O();
      const load = earlier => { Object.assign(O, { many: 'repeat', step: 'repeat', player: 'alice', earlier, chosen: null, stock: { RA: { TIN: 1e6 } }, wallet: {}, prices: {} }); api.planRepeats(); return [...O.chosen].join(); };
      // Two stand-ins that change places with the clock: a redraw must not plan again.
      load([past(1, { offers: [offer(1, { queued: 4 }), offer(7, { rent_int: 10, unit_hours: .11 }), offer(8, { start: new Date(clock + 9e5).toISOString() })] })]);
      const shown = api.chosenOrders(O.rows)[0].plotId, planned = O.planned;
      clock += 36e5; api.repeatResults(); api.repeatResults();
      let signed = null; newRun = orders => { signed = orders; throw new Error('enough'); }; walletReady = () => true; allConfirmations = () => [];
      await api.signMany().catch(() => {});
      assert(signed?.length === 1 && signed[0].plotId === shown && O.planned === planned, 'the drawn row is the signed one');
      assert(load([past(1), past(2, { open: 1 })]) === '1|TBAR', 'an order that still runs is not ticked');
      api.rememberMove({ key: '5|TBAR', plotId: '5', symbol: 'TBAR' }, 'alice');
      assert(load([past(5)]) === '', 'what was just placed is not ticked while the game still lags behind');
      const real = Date.now; Date.now = () => real() - 20 * 60 * 1000;   // moved twenty minutes ago
      api.rememberMove({ key: '3|TBAR', plotId: '4', symbol: 'TBAR' }, 'alice');
      Date.now = real;
      assert(load([past(4, { id: 50 }), past(3, { id: 40 })]) === '4|TBAR', 'the same order is not ticked at its old and its new building');
      assert(load([past(4, { id: 50 }), past(3, { id: 60 })]) === '4|TBAR,3|TBAR', 'a newer order at the old building counts again');
      // Planned again: only the very same earlier orders are ticked, whatever else now stands at that building.
      let asked = '', answer = [];
      fetch = async url => { asked += String(url); return { ok: true, json: async () => ({ products: [], orders: answer, stock: { RA: { TIN: 1e6 } }, wallet: {}, prices: {} }) }; };
      const again = async orders => { answer = orders; asked = ''; O.run = { items: [{ state: 'failed', order: { key: '7|TBAR', earlier: 50 } }] }; api.planRest(); await new Promise(done => setTimeout(done, 20)); return [...O.chosen].join(); };
      assert(await again([past(7, { id: 99, open: 1 })]) === '' && asked.includes('keep=50') && O.notice.startsWith('1 order is'), `the order just placed is never ticked: ${[...O.chosen]} ${asked}`);
      assert(await again([past(7, { id: 50, open: 1 })]) === '7|TBAR' && !O.notice, 'the order that is missing comes back');
      assert(await again([past(7, { id: 50, rent_int: 10 })]) === '', 'a higher fee is the choice of the player');
      // X takes the last place at building 1, Y stands in at 2. Without X, Y would fall back to building 1 and its higher fee.
      O.keep = null;
      const dear = offer(1, { rent_int: 50, queued: 3 }), x = past(1, { id: 9, rent_int: 50, offers: [dear] }), y = past(1, { id: 8, symbol: 'CBAR', offers: [dear, offer(2)] });
      assert(load([x, y]) === '1|TBAR,1|CBAR' && O.rows[1].order.plotId === '2', 'both fit');
      O.chosen.delete('1|TBAR'); api.planRepeats();
      assert([...O.chosen].join() === '', 'the one that became dearer is unticked');
      O.chosen.add('1|CBAR'); api.planRepeats('1|CBAR'); api.planRepeats();
      assert([...O.chosen].join() === '1|CBAR' && O.rows[1].raised, 'ticked by hand, it stays');
    })().catch(error => { setTimeout(() => { throw error; }, 0); });""", entry=STATIC / "order-screen.js", source=source)
