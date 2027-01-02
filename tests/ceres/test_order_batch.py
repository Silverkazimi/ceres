"""Splitting an order across buildings and repeating earlier orders: the plan, the server's check, and the signing run."""
import copy
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import routes_work_orders as routes
from ceres.work_order_market import RentalChanged, behind, candidate_rows, earlier_orders, own_terms, stand_ins
from praetoria.land_analysis import LandClient
from .test_order_screen import STATIC, recorded
from .vm_context import run_in_module_context

LATER = (datetime.now(timezone.utc) + timedelta(days=3650)).isoformat()


def rows():
    payload = recorded("candidate_refined_mine")
    payload["data"]["buildings"] += recorded("candidate_refined_others")["data"]["buildings"]
    return candidate_rows(payload, "TBAR")


@pytest.fixture
def api(monkeypatch):
    found = rows()
    for row in found:
        row.update(queued=0, queue_size=4, min_items=1, max_items=1000, max_hours=8760, hours=2, finish=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat())
    state = SimpleNamespace(rows=found, stock={"WOOD": 5000, "TIN": 50000}, sizes=[], live=[], history=[])
    state.stock.update({item["symbol"]: 50000 for row in found for item in row["unit_costs"] if item["symbol"] not in ("WOOD", "TIN")})
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes, "player_for_request", lambda request, player: "player_owner")
    monkeypatch.setattr(routes.client_limits, "limit", lambda request, bucket: None)
    monkeypatch.setattr(routes, "recent", lambda key, fetch, ttl: fetch())
    monkeypatch.setattr(routes, "_read_prices", lambda: {})
    monkeypatch.setattr(routes, "_regional", lambda account, **k: {"PR-BRL-41": {"balances": state.stock}})
    monkeypatch.setattr(routes, "_read_buildings", lambda account, symbol, qty: state.sizes.append((symbol, qty)) or copy.deepcopy(state.rows))
    monkeypatch.setattr(LandClient, "building_work_orders", lambda self, player: state.live)
    monkeypatch.setattr(LandClient, "work_order_history", lambda self, player: state.history)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    state.own = next(row for row in found if row["owner"] == "player_owner")
    state.rental = next(row for row in found if row["owner"] != "player_owner" and row["rentable"])
    def order(row, qty=10, **change):
        own = row["owner"] == "player_owner"
        return {"symbol": "TBAR", "qty": qty, "plot_id": row["plot_id"], "own": own, "source_region_uid": "PR-BRL-41", "dest_region_uid": "PR-BRL-41",
                "max_end_date": LATER, **({} if own else {"max_rent_int": row["rent_int"]}), **change}
    state.order = order
    state.post = lambda *orders: client.post("/api/work-orders/batch-preview", json={"orders": list(orders)})
    state.get = client.get
    return state


def sent(answer):
    return [json.loads(body["json"]) for _kind, body in answer.json()["chunks"][0]["operations"]]


def test_one_approval_carries_own_and_rented_orders_each_on_its_reviewed_terms(api):
    answer = api.post(api.order(api.own, 10), api.order(api.rental, 20))
    assert answer.status_code == 200 and answer.json()["key_tier"] == "Active" and answer.json()["order_ready"]
    own, rented = sent(answer)
    assert (own["plot_id"], own["qty"], rented["plot_id"], rented["qty"]) == (api.own["plot_id"], 10, api.rental["plot_id"], 20)
    assert "max_rent_int" not in own and rented["max_rent_int"] == api.rental["rent_int"]
    assert own["n"] != rented["n"] and own["max_end_date"] and rented["max_end_date"]
    assert sorted(api.sizes) == [("TBAR", 10), ("TBAR", 20)], "every order is read at its own size"


def test_the_orders_of_one_approval_are_paid_out_of_one_stock(api):
    need = next(item["qty"] for item in api.own["unit_costs"] if item["symbol"] == "TIN")
    api.stock["TIN"] = need * 15
    assert api.post(api.order(api.own, 10)).json()["order_ready"]
    both = api.post(api.order(api.own, 10), api.order(api.rental, 10)).json()
    assert both["order_ready"] is False and both["chunks"] == [], "each fits alone, together they do not"


def test_a_building_that_no_longer_fits_is_named_and_nothing_is_handed_out(api):
    row = next(item for item in api.rows if item["plot_id"] == api.rental["plot_id"])
    for change, words in (({"queued": 4}, "queue"), ({"rent_int": row["rent_int"] + 1}, "fee"), ({"min_items": 11}, "")):
        before = dict(row)
        row.update(change)
        answer = api.post(api.order(api.own), api.order({**row, "rent_int": before["rent_int"]})).json()
        row.update(before)
        assert list(answer) == ["problems"] and [item["index"] for item in answer["problems"]] == [1]
        assert words in answer["problems"][0]["reason"].lower()


def test_two_orders_for_one_building_need_two_free_slots(api):
    row = next(item for item in api.rows if item["plot_id"] == api.own["plot_id"])
    assert len(sent(api.post(api.order(api.own), api.order(api.own)))) == 2
    row["queued"] = 3
    assert [item["index"] for item in api.post(api.order(api.own), api.order(api.own)).json()["problems"]] == [1]
    early = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    row["queued"] = 0
    late = api.post(api.order(api.own, max_end_date=early), api.order(api.own, max_end_date=early)).json()
    assert [item["index"] for item in late["problems"]] == [1], "the second one finishes two hours after the first"


@pytest.mark.parametrize("change", [{"qty": 0}, {"qty": 1.5}, {"symbol": "NOPE"}, {"source_region_uid": "PR-XX-1"}, {"dest_region_uid": None},
                                    {"max_end_date": None}, {"own": False}, {"own": 1}])
def test_incomplete_orders_are_refused(api, change):
    assert api.post(api.order(api.own, **change)).status_code == 422


def test_an_approval_holds_one_to_four_orders(api):
    assert api.post().status_code == 422 and api.post(*[api.order(api.own)] * 5).status_code == 422
    assert api.post("x").status_code == 422


def test_an_own_building_is_never_taken_from_another_player(api):
    answer = api.post(api.order(api.rental, own=True)).json()
    assert list(answer) == ["problems"], "a foreign building cannot be ordered as an own one, without its fee"
    with pytest.raises(RentalChanged):
        own_terms(api.rows, account="player_owner", plot_id=api.rental["plot_id"], quantity=5, max_end_date=LATER)


def test_orders_before_this_one_shift_its_finish():
    row = {"plot_id": 1, "queued": 1, "finish": "2027-01-02T10:00:00+00:00"}
    other = {"plot_id": 2, "queued": None, "finish": None}
    moved, same = behind([row, other], 1, 2, 3)
    assert moved["queued"] == 3 and moved["finish"].startswith("2027-01-02T13:00") and same == other


def _past(number, plot=1, symbol="TBAR", qty=100, owner="bob", **change):
    return {"work_order_id": number, "plot_id": plot, "item_symbol": symbol, "total_quantity": qty, "building_owner": owner, "work_order_owner": "alice",
            "destination_region_uid": "RA", "rental_fee_quantity": 2.5, **change}


def test_earlier_orders_are_the_latest_of_each_building_and_item():
    found = earlier_orders([_past(9, qty=70, status=2), _past(8, qty=60, status=3), _past(7, plot=2, status=1)],
                           [_past(5), _past(6, plot=3, owner="alice"), _past(4, plot=4, symbol=None), _past(3, plot=5, work_order_owner="player0007")], "alice")
    assert [(row["plot_id"], row["qty"], row["open"], row["own"]) for row in found] == [(1, 70, 2, False), (2, 100, 0, False), (3, 100, 0, True)]
    assert found[1]["rent_int"] == 25 and found[2]["rent_int"] == 0
    assert len(earlier_orders([], [_past(number, plot=number) for number in range(1, 60)], "alice")) == 24


def test_stand_ins_cost_no_more_and_can_take_the_order():
    base = {"queued": 0, "queue_size": 4, "min_items": 1, "max_items": 1000, "max_hours": 720, "hours": 2, "unit_costs": [1], "region": "RA", "finish": LATER, "rentable": True}
    def row(plot, owner, fee, **change):
        return {**base, "plot_id": plot, "owner": owner, "rent_int": fee, **change}
    listed = [row(1, "bob", 30), row(2, "alice", None), row(3, "carol", 25), row(4, "dave", 26), row(5, "player0007", 10, queued=4), row(6, "fay", 10, min_items=101), row(7, "gus", 0, rentable=False)]
    order = {"plot_id": 1, "qty": 100, "own": False, "rent_int": 25}
    assert [item["plot_id"] for item in stand_ins(listed, order, "alice")] == [1, 2, 3]
    assert [item["plot_id"] for item in stand_ins(listed, {**order, "plot_id": 2, "own": True, "rent_int": 0}, "alice")] == [2], "an own order never turns into a rental"


def test_repeat_route_checks_every_earlier_order(api):
    api.live = [_past(9, plot=api.own["plot_id"], owner="player_owner", work_order_owner="player_owner", status=2)]
    api.history = [_past(3, plot=api.rental["plot_id"], owner=api.rental["owner"], work_order_owner="player_owner"), _past(2, symbol="GONE", work_order_owner="player_owner")]
    body = api.get("/api/work-orders/repeats").json()
    assert [(row["plot_id"], row["open"]) for row in body["orders"]] == [(api.own["plot_id"], 1), (api.rental["plot_id"], 0)]
    assert all(order["to_region"] and order["id"] for order in body["orders"])
    assert all(order["offers"][0]["plot_id"] == order["plot_id"] for order in body["orders"]) and body["stock"]["PR-BRL-41"]["TIN"]
    assert api.sizes == [("TBAR", 100)], "the same item and size is read once"


def test_only_resources_keep_a_delivery_region(api):
    api.history = [_past(3, symbol="FT", work_order_owner="player_owner"), _past(2, work_order_owner="player_owner")]
    assert [(row["symbol"], row["dest"], row["to_region"]) for row in api.get("/api/work-orders/repeats").json()["orders"]] == [("FT", None, False), ("TBAR", "RA", True)]


def test_an_order_planned_again_is_that_order_and_not_a_newer_one(api):
    """100 went to plot 7 after plot 7's own 50 failed: planning again must bring back the 50, never the 100."""
    api.history = [_past(9, plot=7, qty=100, work_order_owner="player_owner"), _past(5, plot=7, qty=50, work_order_owner="player_owner")]
    def sizes(query=""):
        return [(row["id"], row["qty"]) for row in api.get(f"/api/work-orders/repeats{query}").json()["orders"]]
    assert sizes() == [(9, 100)]
    assert sizes("?keep=5") == [(5, 50)]
    assert sizes("?keep=4") == [(9, 100)]
    assert api.get("/api/work-orders/repeats?keep=x").status_code == 422


def test_repeat_route_says_when_the_history_cannot_be_read(api, monkeypatch):
    def broken(self, player):
        raise OSError("offline")
    monkeypatch.setattr(LandClient, "work_order_history", broken)
    assert api.get("/api/work-orders/repeats").status_code == 502


def test_history_read_pages_and_refuses_an_unknown_answer():
    urls = []
    def client(answers):
        answers = iter(answers)
        return LandClient(transport=SimpleNamespace(get_json=lambda url: urls.append(url) or SimpleNamespace(data=next(answers))))
    page = lambda count: {"status": "success", "data": {"orders": [{}] * count}}
    assert len(client([page(50), page(3)]).work_order_history("alice")) == 53 and "offset=50" in urls[1]
    with pytest.raises(Exception):
        client([{"status": "success", "data": {}}]).work_order_history("alice")


# The plan

PLAN = r"""
  const assert = (ok, text) => { if (!ok) throw new Error(text); };
  const H = 3.6e6, now = Date.parse('2027-01-02T12:00:00Z');
  const row = (id, more = {}) => ({ plot_id: id, region: 'RA', maintainer: `maintainer${id}`, start: new Date(now).toISOString(), unit_hours: .1, queued: 0, queue_size: 4, min_items: 1, max_items: 100000, max_hours: 720,
    rentable: true, rent_int: 25, unit_costs: [{ type: 'LR', symbol: 'TIN', qty: 10 }], ...more });
  const stock = { RA: { TIN: 1e6 }, RB: { TIN: 1e6 } };
  const split = (rows, amount, { net = false, regions = ['RA', 'RB'], held = stock, minHours = 0, dest = 'RA', blueprint = false } = {}) =>
    splitPlans(rows.map(item => splitCandidate(item, { now, dest, blueprint, prices: { TIN: 1 }, own: item.maintainer === 'alice', minHours })), { target: { amount, net }, regions, stock: held, now });
  const total = plan => plan.orders.reduce((sum, order) => sum + order.gross, 0);
"""


def plan(body, entry="order-split.js"):
    run_in_module_context(PLAN + body, entry=STATIC / entry)


def test_a_split_uses_every_building_when_that_is_faster():
    plan(r"""
      const plans = split([row(1, { owner: 'alice' }), row(2, { rent_int: 0 }), row(3, { rent_int: 0 })], 300);
      assert(plans.fast.orders.length === 3 && total(plans.fast) === 300, 'three equal parts');
      assert(Math.abs(plans.fast.finish - now - 10 * H) < 6e4, `each takes a third: ${(plans.fast.finish - now) / H}`);
      assert(Math.abs(plans.single.finish - now - 30 * H) < 6e4, 'one order takes three times as long');
      const busy = split([row(1), row(2, { start: new Date(now + 100 * H).toISOString() })], 100);
      assert(busy.fast.orders.length === 1 && busy.fast.orders[0].plotId === '1', 'a building that is busy for days does not help');
    """)


def test_a_split_keeps_every_limit_of_the_buildings():
    plan(r"""
      const plans = split([row(1, { max_items: 40, queued: 2 }), row(2, { min_items: 90 }), row(3, { max_hours: 5 }), row(4, { queued: 4 })], 300);
      const per = new Map();
      for (const key of ['fast', 'best', 'cheap']) for (const order of plans[key].orders) {
        const { min_items: least, max_items: most, max_hours: hours, queue_size: size, queued } = order.row;
        assert(order.gross >= least && order.gross <= most && order.gross * .1 <= hours + 1e-9, `${key} ${order.plotId} ${order.gross}`);
        per.set(key + order.plotId, (per.get(key + order.plotId) || 0) + 1);
        assert(per.get(key + order.plotId) <= size - queued, 'free slots'); assert(order.plotId !== '4', 'a full queue takes nothing');
      }
      assert(total(plans.fast) === 300, 'the whole amount');
    """)


def test_a_split_brings_the_minimum_after_tax_fee_and_transport():
    plan(r"""
      const plans = split([row(1, { owner: 'alice' }), row(2, { region: 'RB' }), row(3, { rent_int: 100 })], 500, { net: true });
      for (const key of ['fast', 'best', 'cheap']) assert(plans[key].net >= 500 - 1e-6 && plans[key].net < 503, `${key} ${plans[key].net}`);
      const alone = split([row(1, { owner: 'alice' })], 500, { net: true }).cheap;  // no fee and no transport, so nothing is cheaper
      assert(plans.cheap.cost <= alone.cost * 1.001 + 1e-6, `as cheap as the own building alone, to a thousandth: ${plans.cheap.cost} ${alone.cost}`);
      assert(plans.cheap.cost <= plans.best.cost + 1e-6 && plans.best.finish <= plans.cheap.finish && plans.fast.finish <= plans.best.finish, 'cheaper or sooner');
      assert(plans.best.cost <= plans.cheap.cost * 1.06, 'the best plan costs about 5% more at most');
    """)


def test_a_split_shares_the_stock_of_all_regions_and_says_what_is_missing():
    plan(r"""
      const held = { RA: { TIN: 1500 }, RB: { TIN: 1000 } };
      const plans = split([row(1), row(2), row(3)], 250, { held });
      const used = region => plans.fast.orders.filter(order => order.source === region).reduce((sum, order) => sum + order.gross * 10, 0);
      assert(used('RA') <= 1500 && used('RB') <= 1000 && total(plans.fast) === 250, 'never more than a region holds');
      const { missing } = split([row(1), row(2)], 400, { held });
      assert(missing.most === 250 && missing.short[0].symbol === 'TIN' && missing.short[0].held === 2500 && missing.short[0].required === 4000, JSON.stringify(missing));
      assert(split([row(1, { queued: 4 })], 10).missing.buildings === 0, 'no free building');
    """)


def test_a_split_makes_no_tiny_orders_and_handles_blueprints():
    plan(r"""
      const rows = Array.from({ length: 9 }, (_, id) => row(id + 1));
      assert(split(rows, 120, { minHours: 4 }).fast.orders.every(order => order.gross * .1 >= 4 - 1e-9), 'at least four hours in a rented slot');
      assert(split(rows, 10, { minHours: 4 }).fast.orders.length === 1, 'a small amount stays one order');
      const towers = split([row(1, { unit_hours: 4 }), row(2, { unit_hours: 4 })], 2, { net: true, blueprint: true, dest: null });
      assert(towers.fast.orders.length === 2 && towers.fast.net >= 2 && towers.fast.orders.every(order => order.dest === null), 'two at once');
    """)


REPEAT = PLAN + r"""
  const past = (plot, more = {}) => ({ plot_id: plot, symbol: 'TBAR', qty: 100, dest: 'RA', own: false, maintainer: `maintainer${plot}`, rent_int: 25, open: 0, offers: [row(plot)], ...more });
  const again = (orders, more = {}) => repeatPlan(orders, { regions: ['RA', 'RB'], stock, prices: {}, account: 'alice', now, ...more });
"""


def repeat(body):
    run_in_module_context(REPEAT + body, entry=STATIC / "order-split.js")


def test_repeated_orders_keep_their_size_whatever_the_fee():
    repeat(r"""
      const [same, dearer] = again([past(1), past(2, { offers: [row(2, { rent_int: 40 })] })]);
      assert(same.order.gross === 100 && !same.moved && !same.raised, 'the same order');
      assert(dearer.order.gross === 100 && dearer.raised && dearer.order.rentInt === 40, 'a higher fee is pointed out, the size stays');
    """)


def test_a_full_queue_moves_the_order_to_another_building_only_when_allowed():
    repeat(r"""
      const full = past(1, { offers: [row(1, { queued: 4 }), row(7, { owner: 'alice', rent_int: null }), row(8)] });
      const [moved] = again([full]);
      assert(moved.moved && moved.instead === 'Queue full' && moved.order.plotId === '7' && moved.order.own, 'an own building comes first');
      const [stays] = again([full], { replace: false });
      assert(!stays.order && stays.reason === 'Queue full', 'otherwise it says why');
      assert(!again([past(1, { offers: [row(1, { queued: 4 }), row(8, { rent_int: 26 })] })])[0].order, 'never at a higher fee');
      assert(again([past(1, { offers: null })])[0].reason === 'Could not be checked', 'an unread building');
    """)


def test_repeated_orders_share_one_stock_and_fill_queues_as_they_go():
    repeat(r"""
      const one = [past(1, { offers: [row(1, { queued: 3 })] }), past(1, { symbol: 'IBAR', offers: [row(1, { queued: 3 })] })];
      const [first, second] = again(one);
      assert(first.order && !second.order && second.reason === 'Queue full', 'one free slot takes one order');
      const held = { RA: { TIN: 1500 } };
      const list = [past(1), past(2)];
      assert(again(list, { stock: held }).map(item => Boolean(item.order)).join() === 'true,false', 'the stock covers one');
      assert(again(list, { stock: held, chosen: new Set(['2|TBAR']) }).map(item => Boolean(item.order)).join() === 'false,true', 'the chosen one is served first');
      assert(again([past(1)], { stock: { RA: { TIN: 5 } } })[0].reason === 'short:TIN', 'the missing input is named');
      const two = again([past(1, { offers: [row(1)] }), past(1, { symbol: 'IBAR', offers: [row(1)] })]);
      assert(Math.round((two[1].order.finish - now) / H) === 20, 'the second one waits for the first');
    """)


def test_a_repeated_order_keeps_its_delivery_and_never_gains_a_transport_fee():
    repeat(r"""
      assert(again([past(1, { dest: 'RZ' })])[0].reason === 'You have no land where it was delivered', 'never another region without a word');
      assert(again([past(1, { dest: null, to_region: true })])[0].reason === 'Its delivery is unknown', 'nothing is guessed');
      const full = row(1, { queued: 4 }), far = row(7, { owner: 'alice', region: 'RB' });
      assert(!again([past(1, { offers: [full, far] })])[0].order, 'a stand-in in another region would cost 5% more');
      assert(again([past(1, { offers: [{ ...full, region: 'RB' }, far] })])[0].order.plotId === '7', 'unless the order paid transport before');
    """)


def test_a_blueprint_is_repeated_to_the_thousandth():
    repeat(r"""
      for (const qty of [1.115, 1.12, 2.007, 33.333]) {
        const [{ order }] = again([past(1, { symbol: 'TOWER.L3', qty, dest: null })], { isBlueprint: () => true });
        assert(order.gross === qty, `${qty} became ${order.gross}`);
      }
    """)


def test_every_possible_split_has_all_three_plans_within_every_limit():
    plan(r"""
      let seed = 7; const R = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648, I = (a, b) => a + Math.floor(R() * (b - a + 1));
      let done = 0;
      for (let round = 0; round < 700; round += 1) {
        const net = R() < .5, blueprint = R() < .25;
        const rows = Array.from({ length: I(1, 7) }, (_, at) => row(at + 1, { maintainer: R() < .3 ? 'alice' : `o${at}`, region: R() < .5 ? 'RA' : 'RB', rent_int: I(0, 120), unit_hours: R() * .3 + .01, queued: I(0, 4), min_items: I(1, 60), max_items: I(60, 400),
          max_hours: I(24, 100), start: new Date(now + I(-50, 50) * H).toISOString(), unit_costs: [{ type: 'LR', symbol: 'TIN', qty: I(1, 10) }] }));
        const held = { RA: { TIN: I(0, 5000) }, RB: { TIN: I(0, 5000) } }, amount = net ? I(1, 60000) / 100 : I(1, 600);
        const plans = split(rows, amount, { net, blueprint, held, dest: blueprint ? null : 'RA', minHours: I(0, 3) });
        if (plans.missing) continue;
        done += 1;
        for (const key of ['fast', 'best', 'cheap']) {
          assert(plans[key], `round ${round} has no ${key} plan`);
          const used = { RA: 0, RB: 0 }, slots = {};
          for (const { row: building, gross, source, plotId } of plans[key].orders) {
            assert(gross >= building.min_items - 1e-9 && gross <= building.max_items && gross * building.unit_hours <= building.max_hours + 1e-6, 'limits');
            used[source] += gross * building.unit_costs[0].qty; slots[plotId] = (slots[plotId] || 0) + 1;
            assert(slots[plotId] <= building.queue_size - building.queued, 'slots');
          }
          assert(used.RA <= held.RA.TIN + 1e-6 && used.RB <= held.RB.TIN + 1e-6, 'stock');
          assert((net ? plans[key].net : plans[key].gross) >= amount - 1e-6, 'the whole amount');
        }
      }
      assert(done > 200, done);
    """)


# Signing

RUN = r"""(async () => {
  const assert = (ok, text) => { if (!ok) throw new Error(text); };
  const order = (id, own = false) => ({ plotId: String(id), symbol: 'TBAR', gross: 10, own, source: 'RA', dest: 'RA', rentInt: own ? 0 : 25, finish: Date.now() + 1e6, row: {}, amount: { net: 9 } });
  const asked = [], shown = [], placed = [];
  const op = (item, n, change = {}) => ['custom_json', { id: 'sm_place_work_order', required_auths: ['alice'], required_posting_auths: [], json: JSON.stringify({ n, app: 'ceres/1.0.0', plot_id: item.plot_id, symbol: item.symbol, qty: item.qty,
    source_region_uid: item.source_region_uid, dest_region_uid: item.dest_region_uid, ...(item.own ? {} : { max_rent_int: item.max_rent_int }), max_end_date: item.max_end_date, time_crystals: 0, ...change }) }];
  const fine = orders => ({ account: 'alice', key_tier: 'Active', order_ready: true, order_funding: [], work_order_app: 'ceres/1.0.0', chunks: [{ operations: orders.map((item, at) => op(item, `n${asked.length}${at}`)) }] });
  let answer = fine, verdict = async () => ({ state: 'confirmed', txId: 'tx' }), wallet = async () => ({ txId: 'tx' }), open = true;
  fetch = async (url, options) => { const { orders } = JSON.parse(options.body); return { ok: true, json: async () => answer(orders) }; };
  registerReview = async () => ({ actionId: 'a' });
  requestBroadcastThroughGate = async (account, operations, progress, key) => { asked.push({ operations, key }); return wallet(); };
  confirmAction = options => verdict(options);
  const sign = async (orders, more = {}) => { asked.length = placed.length = 0; const run = newRun(orders, { player: 'alice', plannedAt: Date.now() });
    await signRun(run, { stillOpen: () => open, draw: () => shown.push(run.title), placed: item => placed.push(item.id), itemName: symbol => symbol, ...more }); return run; };
  const states = run => run.items.map(item => item.state).join();
"""


def signing(body):
    run_in_module_context(RUN + body + "process.exit(0); })().catch(error => { setTimeout(() => { throw error; }, 0); });", entry=STATIC / "order-batch.js")


def test_six_orders_take_two_approvals():
    signing(r"""
      const run = await sign([1, 2, 3, 4, 5, 6].map(id => order(id, id < 3)));
      assert(asked.map(item => item.operations.length).join() === '4,2' && asked.every(item => item.key === 'Active'), 'four and two');
      assert(states(run) === Array(6).fill('confirmed').join() && placed.length === 6 && run.title === 'All 6 work orders placed' && run.tone === 'good', run.title);
    """)


def test_one_building_that_no_longer_fits_does_not_hold_up_the_others():
    signing(r"""
      answer = orders => orders.length === 3 ? { problems: [{ index: 1, reason: 'Its queue is full.' }] } : fine(orders);
      const run = await sign([order(1), order(2), order(3)]);
      assert(states(run) === 'confirmed,failed,confirmed' && asked.length === 1, states(run));
      assert(run.items[1].text === 'Its queue is full.' && unplaced(run).length === 1, 'the reason stays with the order');
    """)


def test_an_order_without_a_result_is_never_offered_again():
    signing(r"""
      verdict = async () => { throw new Error('offline'); };
      const run = await sign([1, 2, 3, 4, 5].map(id => order(id)));
      assert(states(run) === 'unknown,unknown,unknown,unknown,unsigned' && asked.length === 1, states(run));
      assert(unplaced(run).map(item => item.id).join() === '4', 'only what was never sent');
      assert(run.text.includes('no result yet') && run.tone !== 'good', run.text);
      verdict = async () => ({ state: 'domain-rejected', txId: 'tx', result: { op_outcomes: [{ outcome: 'done' }, { outcome: 'refused', error: 'No.' }, {}] } });
      const mixed = await sign([order(1), order(2), order(3)]);
      assert(states(mixed) === 'confirmed,failed,unknown' && unplaced(mixed).length === 1 && placed.join() === '0', states(mixed));
      wallet = async () => { throw Object.assign(new Error('unclear'), { ambiguousBroadcast: true }); };
      let looked = 0; verdict = async ({ txId }) => { looked += txId === null; return { state: 'confirmed' }; };
      assert(states(await sign([order(1)])) === 'confirmed' && looked === 1, 'an unclear answer of the wallet is looked up, not repeated');
    """)


def test_a_declined_approval_stops_the_rest():
    signing(r"""
      wallet = async () => { throw new Error('Request was canceled by the user.'); };
      const run = await sign([1, 2, 3, 4, 5].map(id => order(id)));
      assert(states(run) === Array(5).fill('unsigned').join() && asked.length === 1 && run.text.includes('canceled'), run.text);
      wallet = async () => ({ txId: 'tx' }); verdict = async () => ({ state: 'never-sent' });
      assert(states(await sign([1, 2, 3, 4, 5].map(id => order(id)))) === Array(5).fill('unsigned').join() && asked.length === 1, 'proven not sent');
      open = false;
      assert(states(await sign([order(1)])) === 'unsigned' && !asked.length, 'a closed screen opens no wallet');
    """)


def test_an_open_order_of_another_tab_stops_the_run_but_its_own_do_not():
    signing(r"""
      let other = '';
      const otherOrder = nonces => { assert(nonces.size === asked.length * 4, 'the run knows its own orders'); return asked.length ? other : ''; };
      assert(states(await sign([1, 2, 3, 4, 5].map(id => order(id)), { otherOrder })) === Array(5).fill('confirmed').join(), 'own orders do not count');
      other = 'Your last order is not confirmed yet.';
      const run = await sign([1, 2, 3, 4, 5].map(id => order(id)), { otherOrder });
      assert(states(run).endsWith('unsigned') && asked.length === 1 && run.text.includes(other), run.text);
    """)


def test_an_operation_that_differs_from_the_plan_is_never_signed():
    signing(r"""
      for (const change of [{ qty: 11 }, { plot_id: 9 }, { symbol: 'IBAR' }, { max_rent_int: 26 }, { source_region_uid: 'RB' }, { dest_region_uid: 'RB' }, { time_crystals: 1 }, { max_end_date: '2099-01-01T00:00:00Z' }, { max_end_date: 'x' }]) {
        answer = orders => ({ ...fine(orders), chunks: [{ operations: orders.map((item, at) => op(item, `n${at}`, change)) }] });
        assert(states(await sign([order(1)])) === 'unsigned' && !asked.length, JSON.stringify(change));
      }
      answer = orders => ({ ...fine(orders), chunks: [{ operations: [...fine(orders).chunks[0].operations, op(orders[0], 'x')] }] });
      await sign([order(1)]); assert(!asked.length, 'an extra order');
      answer = orders => ({ ...fine(orders), account: 'player0007' }); await sign([order(1)]); assert(!asked.length, 'another account');
    """)


def test_the_signer_takes_up_to_four_different_orders():
    run_in_module_context(r"""
      const body = (n, more = {}) => ['custom_json', { id: 'sm_place_work_order', required_auths: ['alice'], required_posting_auths: [], json: JSON.stringify({ plot_id: 7, symbol: 'TBAR', qty: 10, time_crystals: 0, n, app: 'ceres/1.0.0',
        source_region_uid: 'PR-BRL-41', dest_region_uid: 'PR-BRL-41', max_end_date: '2026-12-24T16:00:16.766Z', ...more }) }];
      const ok = list => isActiveWorkOrder('alice', list, 'ceres/1.0.0');
      const ids = ['0123456789', '1123456789', '2123456789', '3123456789', '4123456789'];
      if (!ok(ids.slice(0, 1).map(n => body(n))) || !ok(ids.slice(0, 4).map(n => body(n)))) throw Error('one to four orders');
      if (ok(ids.map(n => body(n))) || ok([body(ids[0]), body(ids[0])]) || ok([body(ids[0]), body(ids[1], { qty: 0 })]) || ok([])) throw Error('five, the same one twice, or a broken one');
    """, entry=STATIC / "transaction-queue.js")
