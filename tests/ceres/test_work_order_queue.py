from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from praetoria.land_analysis import LandClient, SchemaError
from .vm_context import read_entry_source, run_in_module_context


def test_production_details_prioritize_plot_outputs_without_construction_costs():
    static = Path(__file__).resolve().parents[2] / "ceres/static"
    run_in_module_context(r"""
      const target = {name: 'Mill', level: 2, order_recipes: {OBSIDIAN: {}, BASALT: {}},
        orders: [{name: 'Basalt', symbol: 'BASALT'}, {name: 'Obsidian', symbol: 'OBSIDIAN'}]};
      const live = {...target, can_specialize: true, specializations: ['OBSIDIAN']};
      const html = buildingFactsHtml(target, {liveBuilding: live});
      if (html.indexOf('Obsidian') < 0 || html.indexOf('Obsidian') > html.indexOf('Basalt') ||
          !html.includes('is-available-output') || !html.includes('obsidian_200.webp') ||
          html.includes('ws-construction')) throw new Error('Production details do not reflect the live plot');
      const upgrade = buildingConstructionHtml({ ...target, level: 3, construction: {construction_pp_required: 2000000} }, 'Plains');
      if (!upgrade.includes('Construction cost to reach level 3') ||
          !upgrade.includes('Required materials from this plot’s region')) throw new Error('Construction level and materials unclear');
    """, entry=static / "building-preview.js")
    run_in_module_context(r"""
      const html = worksiteCellHtml({resource:'HELIO', worksite_type:'Weyr Pylon'});
      const items = html.match(/data-tip-items="([^"]+)"/)?.[1];
      if (!items?.includes('resources/helio_200.webp') || !items.includes('Heliostones')) throw new Error('Structure output tooltip omitted its icon');
    """, entry=static / "ws-build.js")


def test_work_order_queue_reads_each_page_for_the_same_plot(monkeypatch):
    client = LandClient()
    urls = []

    def get_json(url):
        params = parse_qs(urlsplit(url).query)
        urls.append(params)
        first = params["offset"] == ["0"]
        orders = [{"plot_id": 123, "work_order_id": i} for i in (range(50) if first else [50])]
        return SimpleNamespace(data={"status": "success", "data": {"total_count": 51, "orders": orders}})

    monkeypatch.setattr(client.transport, "get_json", get_json)
    assert len(client.building_work_orders("player0006", 123)) == 51
    assert urls == [
        {"player": ["player0006"], "plot_id": ["123"], "limit": ["50"], "offset": [str(offset)]}
        for offset in (0, 50)
    ]


def test_plot_queue_can_read_orders_from_every_player(monkeypatch):
    client = LandClient()
    urls = []

    def get_json(url):
        urls.append(parse_qs(urlsplit(url).query))
        return SimpleNamespace(data={"status": "success", "data": {"total_count": 1,
                               "orders": [{"plot_id": 123, "work_order_id": 8}]}})

    monkeypatch.setattr(client.transport, "get_json", get_json)
    assert client.building_work_orders(None, 123) == [{"plot_id": 123, "work_order_id": 8}]
    assert urls == [{"plot_id": ["123"], "limit": ["50"], "offset": ["0"]}]
    with pytest.raises(ValueError):
        client.building_work_orders(None)


def test_work_order_queue_rejects_another_plots_rows(monkeypatch):
    client = LandClient()
    monkeypatch.setattr(client.transport, "get_json", lambda _url: SimpleNamespace(
        data={"status": "success", "data": {"orders": [{"plot_id": 456}]}},
    ))
    with pytest.raises(SchemaError, match="Invalid live work order response"):
        client.building_work_orders("player0006", 123)


def test_account_order_list_keeps_work_in_progress_but_claim_preview_only_returns_ready(monkeypatch):
    from ceres import routes_board

    orders = [{"work_order_id": status, "status": status, "total_quantity": 100,
               "player_quantity": 90, "item_symbol": "IBAR", "end_date": "2026-12-20T15:00:00Z"}
              for status in (1, 2, 3)]
    orders[1].update(work_order_owner="alice", destination_region_uid="PR-BRL-41", time_crystals_used=10)
    orders.append({**orders[1], "work_order_id": 4, "work_order_owner": "someone_else"})
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_board, "player_for_request", lambda *_: "alice")
    monkeypatch.setattr(routes_board.client_limits, "limit", lambda *_: None)
    monkeypatch.setattr(LandClient, "building_work_orders", lambda *_: orders)
    import json
    current = json.loads(routes_board.current_work_orders(SimpleNamespace(method="GET")).body)
    claim = json.loads(routes_board.ready_work_orders(SimpleNamespace(method="POST")).body)
    assert [row["status"] for row in current["orders"]] == [1, 2, 3, 2]
    assert current["orders"][1]["repeat_order"] == {
        "qty": 100, "symbol": "IBAR", "time_crystals": 10,
        "source_region_uid": None, "dest_region_uid": "PR-BRL-41",
    }
    assert current["orders"][1]["destination_region_uid"] == "PR-BRL-41"
    assert "destination_region_uid" not in current["orders"][3]
    assert all("repeat_order" not in current["orders"][index] for index in (0, 2, 3))
    assert current["orders"][2]["end_date"] == "2026-12-20T15:00:00Z"
    assert [row["work_order_id"] for row in claim["orders"]] == [1]
    assert claim["operation_count"] == 1


def test_order_in_a_rented_building_names_the_owner_and_their_share():
    from ceres.routes_board import _order_rental

    order = {"building_owner": "owner", "total_quantity": 1163, "rental_fee_quantity": 46.52}
    assert _order_rental(order, "alice") == {"owner": "owner", "fee_quantity": 46.52, "fee_percent": 4.0}
    assert _order_rental({**order, "rental_fee_quantity": 29.08}, "alice")["fee_percent"] == 2.5
    assert _order_rental({**order, "rental_fee_quantity": 0}, "alice")["fee_percent"] == 0
    assert _order_rental({**order, "total_quantity": 1, "rental_fee_quantity": .03}, "alice")["fee_percent"] is None, "too rounded for a percentage"
    for odd in (None, "46", float("nan"), True, -1):
        assert _order_rental({**order, "rental_fee_quantity": odd}, "alice") == {"owner": "owner", "fee_quantity": None, "fee_percent": None}
    assert _order_rental(order, "owner") is None and _order_rental({}, "alice") is None


def test_rented_orders_say_where_the_building_stands(monkeypatch):
    import json
    from praetoria import singleflight
    from ceres import routes_board

    singleflight.forget_recent()
    asked = []
    answer = {"plot_id": 109, "region_number": 41, "tract_number": 8, "plot_number": 45, "region_uid": "PR-BRL-41", "territory": "Broken Lands", "player": "owner"}

    def read(self, url):
        asked.append(url)
        if url.endswith("/110"):
            raise OSError("offline")
        building = {"is_rentable": True, "max_queue_size": 4}
        return SimpleNamespace(data={"status": "success", "data": {"current_building": building} if "/buildings/plot/" in url else answer})

    monkeypatch.setattr("praetoria.transport.FixedGetTransport.get_json", read)
    order = {"building_owner": "owner", "plot_id": 109, "work_order_id": 1, "status": 1, "total_quantity": 100, "rental_fee_quantity": 4}
    orders = [order, {**order, "work_order_id": 2, "plot_id": 110}, {**order, "work_order_id": 3, "plot_id": 7, "building_owner": "alice"}]
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_board, "player_for_request", lambda *_: "alice")
    monkeypatch.setattr(routes_board.client_limits, "limit", lambda *_: None)
    queue = [{**order, "work_order_id": 90 + n, "status": status} for n, status in enumerate((1, 2, 3))]
    monkeypatch.setattr(LandClient, "building_work_orders", lambda _self, player, plot_id=None: orders if player == "alice" else queue)
    for _ in range(2):
        rows = json.loads(routes_board.current_work_orders(SimpleNamespace(method="GET")).body)["orders"]
        assert rows[0]["rental"] == {"owner": "owner", "fee_quantity": 4, "fee_percent": 4.0,
                                     "plot": "41-8-45", "region": "PR-BRL-41", "territory": "Broken Lands",
                                     "rentable": True, "queue_used": 2, "queue_size": 4}, "a finished order takes no slot"
        assert rows[1]["rental"] == {"owner": "owner", "fee_quantity": 4, "fee_percent": 4.0}, "the order still shows"
        assert "rental" not in rows[2]
    assert sum(url.endswith("/land/deeds/109") for url in asked) == 1, "a plot never moves"
    assert not any(url.endswith("/land/deeds/7") for url in asked)
    for broken in ({**answer, "plot_id": 5}, {**answer, "tract_number": "8"}, None):
        monkeypatch.setattr("praetoria.transport.FixedGetTransport.get_json", lambda self, url: SimpleNamespace(data={"status": "success", "data": broken}))
        with pytest.raises(SchemaError):
            LandClient().plot_place(109)
    singleflight.forget_recent()


def test_harvest_colours_rented_orders_and_shows_the_owners_share():
    entry = Path(__file__).parents[2] / "ceres/static/harvest-modal.js"
    source = read_entry_source(entry).replace(
        "function workOrdersHtml()", "globalThis.harvestModalState = M;\nfunction workOrdersHtml()", 1,
    )
    run_in_module_context(r"""
      BOARD = { player: 'alice', plots: [] };
      const M = harvestModalState; M.player = 'alice';
      const card = (extra) => { M.workOrders = { orders: [{ work_order_id: 1, plot_id: 9, item_symbol: 'IBAR', total_quantity: 100, status: 2, queue_position: 1, queue_count: 1, ...extra }] }; return workOrdersHtml(); };
      const check = (ok, text) => { if (!ok) throw Error(text); };
      let html = card({ rental: { owner: 'bob<', fee_percent: 4, fee_quantity: 4 } });
      check(html.includes('Rented, 4% to bob&lt;') && html.includes('is-rented') && !html.includes('is-queue-low'), html);
      html = card({ status: 1, rental: { owner: 'bob', fee_percent: null, fee_quantity: 0.03 } });
      check(html.includes('Rented, 0.03 to bob') && html.includes('is-ready is-rented'), html);
      // The rented line replaces the queue line, which moves into its tooltip, so the card stays as high as the others.
      html = card({ queue_count: 2, rental: { owner: 'bob', fee_percent: 4 } });
      check(!html.includes('hm-order-position') && /hm-order-meta">.*hm-order-rental"[^>]*Queue 1 of 2\.[^>]*>Rented, 4%</s.test(html), html);
      const hour = 3.6e6, at = hours => new Date(serverNowMs() + hours * hour + 30000).toISOString();
      html = card({ status: 3, start_date: at(3), end_date: at(9) });
      check(/data-order-begin="[^"]+">Starts in 3h/.test(html) && !html.includes('data-order-finish'), html);
      check(card({ status: 3, start_date: at(-1), end_date: at(9) }).includes('Starting now'), 'a start that has passed');
      check(!card({ status: 3, start_date: null, end_date: at(9) }).includes('Starts'), 'unknown start');
      check(card({ rental: { owner: 'bob', fee_percent: null, fee_quantity: null } }).includes('Rented from bob'), 'unknown share');
      html = card({ rental: { owner: 'bob', fee_percent: 4, plot: '41-8-45', territory: 'Broken Lands' } });
      check(/<span class="ch-plot-badge [^>]*>041-08-045</.test(html) && !html.includes('data-deed-uid'), html);
      const again = { repeat_order: { symbol: 'IBAR', qty: 100, dest_region_uid: 'PR-BRL-41' } };
      const plus = rental => card({ ...again, rental: { owner: 'bob', fee_percent: 4, plot: '41-8-45', ...rental } });
      const blocked = text => text.includes('data-hm="repeat-order"') && text.includes('aria-disabled="true"');
      html = plus({ rentable: true, queue_used: 3, queue_size: 4 });
      check(html.includes('data-hm="repeat-order"') && !blocked(html) && html.includes('Order the same again in this building'), html);
      html = plus({ rentable: true, queue_used: 4, queue_size: 4 });
      check(blocked(html) && html.includes('The queue is full: 4 of 4 slots used.'), html);
      check(blocked(plus({ rentable: false })) && !blocked(plus({})), 'unread facts block nothing');
      html = card({}); check(!html.includes('ented') && html.includes('is-queue-low'), 'own building');
    """, entry=entry, source=source)


def test_account_order_list_reports_positions_in_complete_active_plot_queue(monkeypatch):
    import json
    from ceres import routes_board

    active = {"plot_id": 120, "work_order_id": 9, "status": 2, "start_date": "2026-12-21T11:00:00Z",
              "end_date": "2026-12-21T13:00:00Z"}
    queued = {"plot_id": 120, "work_order_id": 12, "status": 3, "start_date": "2026-12-21T14:00:00Z",
              "end_date": "2026-12-21T15:00:00Z"}
    other_players_order = {"plot_id": 120, "work_order_id": 11, "status": 3, "start_date": "2026-12-21T13:00:00Z"}
    ready = {"plot_id": 120, "work_order_id": 6, "status": 1}
    unavailable = {"plot_id": 121, "work_order_id": 99, "status": 3}

    def read(_self, player, plot_id=None):
        if player == "alice":
            return [queued, active, ready, unavailable]
        if plot_id == 120:
            return [queued, ready, active, other_players_order]
        raise RuntimeError("Plot queue temporarily unavailable")

    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_board, "player_for_request", lambda *_: "alice")
    monkeypatch.setattr(routes_board.client_limits, "limit", lambda *_: None)
    monkeypatch.setattr(LandClient, "building_work_orders", read)
    result = json.loads(routes_board.current_work_orders(SimpleNamespace(method="GET")).body)["orders"]
    assert [row["work_order_id"] for row in result] == [12, 9, 6, 99]
    assert result[0]["end_date"] == queued["end_date"]
    assert (result[0]["queue_position"], result[0]["queue_count"]) == (3, 3)
    assert (result[1]["queue_position"], result[1]["queue_count"]) == (1, 3)
    assert (result[1]["queue_occupied"], result[1]["queue_running"]) == (3, 1)  # the finished order takes no slot
    assert "queue_occupied" not in result[3]
    assert all("queue_position" not in row for row in result[2:])


def test_plot_board_preserves_duplicate_order_icons_and_draws_only_the_active_clock():
    result = run_in_module_context(r"""
    const orders = [
      {status:3, item_symbol:'DREIDAK', total_quantity:125, start_date:'2026-12-21T13:00:00Z', end_date:'2026-12-21T15:00:00Z'},
      {status:2, item_symbol:'DREIDAK', total_quantity:250, start_date:'2026-12-21T11:00:00Z', end_date:'2026-12-21T13:00:00Z'},
      {status:1, item_symbol:'DREIDAK', total_quantity:500}
    ];
    const html = boardOrderIconsHtml(orders, '041-06-056', Date.parse('2026-12-21T12:00:00Z'));
    if ((html.match(/class="board-order-item-art"/g) || []).length !== 3 ||
        (html.match(/board-order-icon is-active/g) || []).length !== 1 ||
        !html.includes('--order-charge:50%') || !html.includes('data-tip-items') ||
        !html.includes('250 Dreidak Bites') || !html.includes('Ready to claim') ||
        !html.includes('Estimated finish')) throw Error('Missing icons, schedule, or structured tooltip');
    """, entry=Path(__file__).parents[2] / "ceres/static/board-work-orders.js", check=False)
    assert result.returncode == 0, result.stderr


def test_plot_queue_summary_keeps_the_building_owner_check_and_hides_customer_amounts(monkeypatch):
    import json
    from ceres import routes_board

    report = {"plots": [{"deed_uid": "D-1", "facts": {"building_type": "Mill", "building_level": 1, "plot_id": 120}}]}
    monkeypatch.setattr("ceres.land199.active", lambda: True)
    monkeypatch.setattr(routes_board, "player_for_request", lambda *_: "alice")
    monkeypatch.setattr(routes_board.client_limits, "limit", lambda *_: None)
    monkeypatch.setattr(routes_board, "_config", lambda *_: None)
    monkeypatch.setattr(routes_board, "_read_snapshot_or_503", lambda *_: (report, None))
    reads = []

    def read(_self, player, plot_id):
        reads.append((player, plot_id))
        return [{"work_order_id": 1, "item_symbol": "DREIDAK", "player_quantity": 430, "work_order_owner": "someone"}]

    monkeypatch.setattr(LandClient, "building_work_orders", read)
    current = json.loads(routes_board.plot_work_orders("D-1", None, whole_plot=True).body)["orders"][0]
    assert reads == [(None, 120)]
    assert current["item_symbol"] == "DREIDAK"
    assert "player_quantity" not in current and "work_order_owner" not in current
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        routes_board.plot_work_orders("D-other", None, whole_plot=True)
    assert error.value.status_code == 404
    assert reads == [(None, 120)]


def test_harvest_repeats_eligible_orders_and_highlights_only_the_last_running_order():
    entry = Path(__file__).parents[2] / "ceres/static/harvest-modal.js"
    source = read_entry_source(entry).replace(
        "function workOrdersHtml()", "globalThis.harvestModalState = M;\nfunction workOrdersHtml()", 1,
    )
    run_in_module_context(r"""
      const plot = { deed_uid: 'deed', plot_id: 1, region: 'PR-BRL-41', region_name: 'Pandon Reach', building: { queue_slots: 4 } };
      BOARD = {player: 'alice', plots: [plot]};
      const previous = {symbol:'IBAR', qty:556, dest_region_uid:'PR-BRL-41', time_crystals:0};
      const order = {work_order_id:10, plot_id:1, item_symbol:'IBAR', status:2, queue_position:1,
        queue_count:1, destination_region_uid:'PR-BRL-41', start_date:'2026-12-21T11:00:00Z', end_date:'2026-12-25T13:00:00Z', repeat_order:previous};
      const M = harvestModalState;
      M.player = 'alice';
      M.workOrders = {orders:[
        order,
        {...order, work_order_id:11, queue_count:2},
        {...order, work_order_id:12, queue_count:undefined},
        {...order, work_order_id:13, status:3},
        {...order, work_order_id:14, status:1},
        {...order, work_order_id:15, queue_count:2, repeat_order:undefined},
      ]};
      const html = workOrdersHtml();
      const end = humanizeInstant(order.end_date, {compactDate:true});
      if (!html.includes('To region 41') || html.includes('Pandon Reach') || html.includes('Queues to watch') || (html.match(/aria-label="New order"/g) || []).length !== 5 || html.includes('>New order</button>') ||
          (html.match(/data-hm="repeat-order"/g) || []).length !== 5 ||
          (html.match(/class="hm-order-card is-queue-low"/g) || []).length !== 1 ||
          !html.includes('data-order-id="10"') ||
          !html.includes(`title="${end.absolute}" aria-label="Finishes ${end.absolute}">${end.local}</time>`) ||
          !/<time [^>]+>[^<]+<\/time><span class="hm-order-time-left"/.test(html)) throw Error('Wrong repeat or finish markup');
      (async () => {
        let opened = 0;
        closeHarvestModal = async () => { M.open = false; };
        openRepeatWorkOrder = async (target, body) => {
          if (target !== plot || body !== previous) throw Error('Wrong plot or order details');
          opened += 1;
        };
        await repeatHarvestWorkOrder('11');
        await repeatHarvestWorkOrder('12');
        await repeatHarvestWorkOrder('13');
        await repeatHarvestWorkOrder('14');
        await repeatHarvestWorkOrder('15');
        await repeatHarvestWorkOrder('10');
        if (opened !== 5) throw Error('Only orders with eligible repeat details should open');
        const asked = [];
        stepScreenStyles = async () => {};
        openOrderScreen = async again => asked.push(again);
        const rental = { owner: 'bob', rentable: true, queue_used: 1, queue_size: 4 };
        M.workOrders = { orders: [{ ...order, work_order_id: 20, plot_id: 99, rental }, { ...order, work_order_id: 21, plot_id: 99, rental: { ...rental, queue_used: 4 } }] };
        for (const id of ['20', '21']) { M.open = true; await repeatHarvestWorkOrder(id); }
        if (opened !== 5 || asked.length !== 1 || asked[0].plotId !== 99 || asked[0].qty !== 556 || asked[0].rental !== rental) throw Error(`Wrong rented repeat: ${JSON.stringify(asked)}`);
      })();
    """, entry=entry, source=source)


def test_work_order_claim_can_close_before_wallet_and_finish_in_background_after_wallet():
    entry = Path(__file__).parents[2] / "ceres/static/harvest-modal.js"
    source = read_entry_source(entry).replace(
        "async function claimReadyWorkOrders() {",
        "globalThis.harvestModalState = M;\nasync function claimReadyWorkOrders() {",
        1,
    )
    result = run_in_module_context(r"""
    (async () => {
      const M = harvestModalState;
      CURRENT_PLAYER = 'player0006';
      const order = {work_order_id: 1, status: 1, item_symbol: 'IBAR'};
      const operations = [['custom_json', {id: 'sm_claim_work_orders'}]];
      walletReady = () => true;
      render = () => {};
      document.getElementById = () => null;
      fetch = async () => ({ok:true, json:async () => ({account:CURRENT_PLAYER, key_tier:'Posting', orders:[order], chunks:[{operations}]})});
      registerReview = async () => ({actionId:'review'});
      const openOrders = () => Object.assign(M, {player:CURRENT_PLAYER, open:true, scopeKind:'orders',
        workOrders:{account:CURRENT_PLAYER, orders:[order]}});
      openOrders();
      let prepared;
      const preparing = new Promise(resolve => { prepared = resolve; });
      let walletOpened = 0;
      requestSignatureThroughGate = async (_account, _ops, _response, _authority, envelope, metadata) => {
        if (envelope !== null) throw Error('The gate should prepare the signing envelope');
        await new Promise((resolve, reject) => {
          metadata.preparationSignal.addEventListener('abort', () => reject(metadata.preparationSignal.reason), {once:true});
          prepared();
        });
        walletOpened += 1;
      };
      const cancelled = claimReadyWorkOrders();
      await preparing;
      await closeHarvestModal();
      await cancelled;
      if (M.open || walletOpened || M.workOrders.pending) throw Error('Closing during preparation must stop a later wallet request');

      openOrders();
      let completeWallet;
      const walletRequested = new Promise(resolve => { prepared = resolve; });
      const submitted = new Promise(resolve => { completeWallet = resolve; });
      requestSignatureThroughGate = async (_account, _ops, _response, _authority, _envelope, metadata) => {
        metadata.onWalletRequested();
        walletOpened += 1;
        prepared();
        return {txId:'claim', submitted};
      };
      confirmAction = async () => ({state:'confirmed'});
      invalidateWorkOrderQueues = () => {};
      balancesChanged = () => {};
      const claim = claimReadyWorkOrders();
      await walletRequested;
      await closeHarvestModal();
      if (M.open || !M.workOrders.pending) throw Error('Closing after the wallet opens must preserve the pending claim');
      completeWallet();
      await claim;
      if (walletOpened !== 1 || M.workOrders.pending || M.workOrders.message !== 'Work orders claimed.')
        throw Error('The claim must finish exactly once after closing');
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=entry, source=source, extra_context_js="context.AbortController = AbortController;", check=False)
    assert result.returncode == 0, result.stderr


def test_opening_the_work_orders_always_reads_the_game_and_never_shows_an_earlier_list():
    """Owner 2026-12-29: "opening the work orders must ALWAYS show online status, never cashed local status"."""
    entry = Path(__file__).parents[2] / "ceres/static/harvest-modal.js"
    source = read_entry_source(entry).replace(
        "async function claimReadyWorkOrders() {",
        "globalThis.harvestModalState = M; globalThis.readOrders = loadWorkOrders; globalThis.ordersHtml = workOrdersHtml;\nasync function claimReadyWorkOrders() {",
        1,
    )
    result = run_in_module_context(r"""
    (async () => {
      const M = harvestModalState, check = (ok, text) => { if (!ok) throw Error(text); };
      CURRENT_PLAYER = 'player0006'; render = () => {}; document.getElementById = () => null; setReadyOrderCount = () => {}; prepareOrderScreen = () => {};
      let answers = [], urls = [];
      fetch = url => new Promise((resolve, reject) => { urls.push(url); answers.push({
        orders: list => resolve({ ok: true, json: async () => ({ orders: list }) }), fail: () => reject(Error('offline')) }); });
      const tick = () => new Promise(resolve => setTimeout(resolve, 0));
      const order = id => ({ work_order_id: id, status: 1, item_symbol: 'IBAR' });
      Object.assign(M, { player: CURRENT_PLAYER, open: true, scopeKind: 'orders', workOrders: null });

      readOrders(); answers[0].orders([order(1)]); await tick();
      check(M.workOrders.orders.length === 1, 'the first list');
      readOrders();
      check(urls.length === 2, 'coming back to the tab reads the game again');
      check(M.workOrders.orders === null && ordersHtml().includes('Loading work orders'), 'the earlier list is not shown meanwhile');
      answers[1].fail(); await tick();
      check(M.workOrders.orders === null && ordersHtml().includes('Work orders unavailable'), 'a failed read shows no earlier list');

      Object.assign(M.workOrders, { busy: true, pending: true, message: 'Approve the claim in your wallet.' });
      readOrders(); check(urls.length === 3, 'also while a claim is open');
      M.workOrders.pending = M.workOrders.busy = false; M.workOrders.claims = 1; M.workOrders.message = 'Work orders claimed.';
      answers[2].orders([order(1)]); await tick();
      check(urls.length === 4 && M.workOrders.orders === null, 'an answer from before the claim is dropped and read again');
      answers[3].orders([]); await tick();
      check(M.workOrders.orders.length === 0 && !M.workOrders.loading, 'the list after the claim');
      check(M.workOrders.message === 'Work orders claimed.', 'the success stays readable');

      M.workOrders.busy = true; M.workOrders.orders = [order(2)]; readOrders();
      check(urls.length === 4 && M.workOrders.reread, 'a claim being prepared keeps its list; the read follows');
      M.workOrders.busy = false; readOrders('The game refused the claim.'); answers[4].orders([]); await tick();
      check(M.workOrders.message === 'The game refused the claim.', 'the reason stays readable');
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=entry, source=source, check=False)
    assert result.returncode == 0, result.stderr


def test_a_buildings_orders_never_start_from_a_queue_read_earlier():
    entry = Path(__file__).parents[2] / "ceres/static/work-order-queue.js"
    result = run_in_module_context(r"""
    (async () => {
      let reads = 0;
      fetch = async () => { reads += 1; return { ok: true, json: async () => ({ orders: [{ work_order_id: reads }] }) }; };
      for (const wholePlot of [true, false]) await refreshWorkOrderQueue('D-1', { wholePlot });
      forgetWorkOrderQueue('D-1');
      if (workOrderQueue('D-1') !== null || workOrderQueue('D-1', { wholePlot: true }) !== null) throw Error('an earlier queue is left');
    })().catch(error => { console.error(error); process.exitCode = 1; });
    """, entry=entry, source=read_entry_source(entry), check=False)
    assert result.returncode == 0, result.stderr
    worksite = (Path(__file__).parents[2] / "ceres/static/worksite.js").read_text()
    opening = worksite.split("export async function openWorksiteModal", 1)[1].split("\n}\n", 1)[0]   # every way into a building's orders
    assert opening.index("forgetWorkOrderQueue(row.deed_uid)") < opening.index("readReadyOrderCount(overlay, row)")
    shown = worksite.split("async function showWorkOrderQueue", 1)[1].split("\n}\n", 1)[0]
    assert "force: true" in shown and "workOrderQueue(row" not in shown


def test_material_plan_prepares_the_missing_food_and_respects_the_mill_queue():
    from datetime import datetime, timezone
    from ceres.work_order_plan import plan_work_orders

    region = "PR-BRL-41"
    report = {"plots": [
        {"deed_uid": "foundry", "facts": {"building_type": "Foundry", "building_level": 2,
            "terrain": "Caldera", "region": region, "plot_id": 101}, "staking_facts": {"grain_food_discount": -0.2}},
        {"deed_uid": "mill", "facts": {"building_type": "Mill", "building_level": 2, "plot": "41-8-61",
            "building_specializations": ["DREIDAK"], "terrain": "Caldera", "region": region, "plot_id": 102}},
    ]}
    resources = {"GRAIN": 100000, "WOOD": 100000, "IRON": 100000, "HELIO": 100000,
                 "ESSENCE": 10, "DREIDAK": 1535}
    body = {"symbol": "IBAR", "qty": 1112}
    result = plan_work_orders(report, "foundry", "alice", "order", body, resources, lambda _: 0, [])
    assert not result["funded"]
    assert result["steps"][0] == {"kind": "acquire", "symbol": "ESSENCE", "needed": 28.3, "source": region,
                                   "reason": "no_producer"}
    order = result["steps"][1]
    assert order["body"]["qty"] == 766 and order["body"]["symbol"] == "DREIDAK"
    assert order["needed"] == 689.4 and order["queue_limit"] == 4 and not order["ready"]
    resources["ESSENCE"] = 100
    full = [{"plot_id": 102, "status": 3, "work_order_id": index, "item_symbol": "DREIDAK"} for index in range(4)]
    result = plan_work_orders(report, "foundry", "alice", "order", body, resources, lambda _: 0, full)
    assert result["steps"][0]["queue_full"] and not result["steps"][0]["ready"]
    assert [item["id"] for item in result["steps"][0]["queue_orders"]] == list(range(4))
    finished = [{**row, "status": 1, "item_symbol": "TBAR"} for row in full]  # waiting for a claim: these take no slot
    for queues in (None, lambda ids: {plot_id: finished for plot_id in ids}):
        step = plan_work_orders(report, "foundry", "alice", "order", body, resources, lambda _: 0, finished,
                                rates={"mill": 360000}, queues=queues)["steps"][0]
        assert step["kind"] == "order" and not step["queue_full"] and not step.get("queue_orders")
    outstanding = [{"plot_id": 102, "status": 2, "player_quantity": 700, "item_symbol": "DREIDAK",
                    "destination_region_uid": region, "start_date": "2026-12-21T23:30:00Z",
                    "end_date": "2026-12-22T00:30:00Z"}]
    result = plan_work_orders(report, "foundry", "alice", "order", body, resources, lambda _: 0, outstanding,
                              now=datetime(2026, 12, 22, tzinfo=timezone.utc))
    assert result["steps"] == [{"kind": "claim", "symbol": "DREIDAK", "needed": 689, "source": region,
                                "arrivals": [{"plot": "41-8-61", "quantity": 689, "eta_seconds": 1800,
                                              "deed_uid": "mill", "status": 2,
                                              "start_date": "2026-12-21T23:30:00Z",
                                              "end_date": "2026-12-22T00:30:00Z"}]}]
    with_goal_queue = plan_work_orders(
        report, "foundry", "alice", "order", body, resources, lambda _: 0, outstanding,
        now=datetime(2026, 12, 22, tzinfo=timezone.utc), rates={"foundry": 360000},
        queues=lambda ids: {plot_id: [{"status": 2, "end_date": "2026-12-22T01:00:00Z"}]
                            for plot_id in ids},
    )
    assert with_goal_queue["eta_seconds"] == 1800
    assert with_goal_queue["goal_finish_seconds"] > 3600


def test_building_goal_shows_required_dec_and_missing_materials_before_workers_are_staged():
    from ceres.work_order_plan import plan_work_orders

    region = "PR-BRL-41"
    report = {"plots": [{
        "deed_uid": "plot", "facts": {"region": region, "terrain": "Plains", "plot_id": 101, "status": "natural"},
        "staking_facts": {"worker_count": 0, "total_construction_pp": 0, "building_dec_staked": 0,
                          "dec_stake_needed_discount": -0.1},
    }]}
    body = {"bldg_type": "assembly", "target_level": 1}
    plan = plan_work_orders(report, "plot", "alice", "build", body, {}, lambda _: 0, [])
    assert not plan["funded"]
    assert any(step["kind"] == "acquire" and step["source"] == region for step in plan["steps"])
    dec = next(item for item in plan["funding"] if item["symbol"] == "DEC")
    assert dec["source"] == "wallet" and dec["shortfall"] >= 45000
    assert "operations" not in plan


def test_upgrade_material_plan_counts_fractional_wallet_blueprint_orders():
    from ceres.work_order_plan import plan_work_orders

    region = "PR-BRL-41"
    report = {"plots": [{
        "deed_uid": "tower", "facts": {"region": region, "terrain": "Tundra", "plot_id": 109061,
                                      "building_type": "Runology Tower", "building_level": 2},
        "staking_facts": {"building_dec_staked": 50000, "grain_food_discount": -0.07},
    }]}
    body = {"bldg_type": "tower", "target_level": 3}
    inventory = {"RESEARCH": 5000, "KARNMIX": 2500}
    assets = lambda symbol: 0 if symbol == "TOWER.L3" else 100000
    plan = plan_work_orders(report, "tower", "alice", "build", body, inventory, assets, [])
    order = next(step for step in plan["steps"] if step["kind"] == "order" and step["body"]["symbol"] == "TOWER.L3")
    assert order["body"] == {"symbol": "TOWER.L3", "qty": 1.12, "source_region_uid": region}
    assert order["needed"] == 1.008

    active = [{"work_order_id": 8314, "plot_id": 109061, "item_symbol": "TOWER.L3",
               "player_quantity": 1.008, "status": 1, "destination_region_uid": None}]
    plan = plan_work_orders(report, "tower", "alice", "build", body, inventory, assets, active)
    claim = next(step for step in plan["steps"] if step["kind"] == "claim" and step["symbol"] == "TOWER.L3")
    assert claim["source"] == "wallet"
    assert claim["needed"] == 1
    assert claim["arrivals"][0]["order_id"] == 8314
    assert not any(step["kind"] == "order" and step["body"]["symbol"] == "TOWER.L3" for step in plan["steps"])


def test_material_plan_splits_by_speed_and_skips_a_queue_that_finishes_too_late():
    from datetime import datetime, timedelta, timezone
    from ceres.work_order_plan import plan_work_orders

    region = "PR-BRL-41"
    now = datetime(2026, 12, 22, tzinfo=timezone.utc)
    report = {"plots": [
        {"deed_uid": "foundry", "facts": {"building_type": "Foundry", "building_level": 2,
            "terrain": "Caldera", "region": region, "plot_id": 101}, "staking_facts": {"grain_food_discount": -0.2}},
        *[{"deed_uid": name, "facts": {"building_type": "Mill", "building_level": level,
            "building_specializations": ["DREIDAK"], "terrain": "Caldera", "region": region, "plot_id": plot_id}}
          for name, level, plot_id in (("fast", 5, 102), ("slower", 2, 103), ("late", 5, 104))],
    ]}
    resources = {"GRAIN": 100000, "WOOD": 100000, "IRON": 100000, "HELIO": 100000,
                 "ESSENCE": 1000, "DREIDAK": 1535}
    live = {102: [], 103: [], 104: [{"status": 3, "end_date": (now + timedelta(hours=5)).isoformat()}]}
    kwargs = {"rates": {"fast": 220000, "slower": 120000, "late": 250000},
              "queues": lambda ids: {key: live[key] for key in ids}, "now": now}
    args = (report, "foundry", "alice", "order", {"symbol": "IBAR", "qty": 1112},
            resources, lambda _: 0, [])
    single = plan_work_orders(*args, **kwargs)
    parallel = plan_work_orders(*args, parallel=True, **kwargs)
    assert [step["deed_uid"] for step in single["steps"]] == ["fast"]
    assert {step["deed_uid"] for step in parallel["steps"]} == {"fast", "slower"}
    assert sum(step["body"]["qty"] for step in parallel["steps"]) == 766
    assert all(step["ready"] for step in parallel["steps"])
    assert parallel["eta_seconds"] == max(step["eta_seconds"] for step in parallel["steps"])
    assert 0 < parallel["eta_seconds"] < single["eta_seconds"]

    # Equal speed can produce a shared completion time with different quantities
    # when one Mill already has work queued.
    for producer in report["plots"][1:]:
        producer["facts"]["building_level"] = 2
    kwargs["rates"] = {name: 360000 for name in ("fast", "slower", "late")}
    live[104][0]["end_date"] = (now + timedelta(seconds=950)).isoformat()
    parallel = plan_work_orders(*args, parallel=True, **kwargs)
    steps = {step["deed_uid"]: step for step in parallel["steps"]}
    first, delayed = steps["fast"], steps["late"]
    assert 4 < first["body"]["qty"] / delayed["body"]["qty"] < 5
    assert 4 < first["production_seconds"] / delayed["production_seconds"] < 5
    assert "start_wait_seconds" not in first
    assert delayed["start_wait_seconds"] == 950
    assert delayed["start_wait_for"] == "building"
    assert delayed["eta_seconds"] == 950 + delayed["production_seconds"]
    assert abs(first["eta_seconds"] - delayed["eta_seconds"]) <= 5
    assert parallel["eta_seconds"] == max(step["eta_seconds"] for step in steps.values())

def test_blueprint_minimum_net_matches_official_tower_order():
    entry = Path(__file__).parents[2] / "ceres/static/order-cost.js"
    run_in_module_context(r"""
      const order = orderYield(1, {blueprint: true, targetNet: true, transported: true});
      if (order.gross !== 1.12 || order.net !== 1.008 || order.tax !== 0.112 || order.transport !== 0)
        throw Error('One net blueprint should use the official 1.12 gross quote');
      if (orderYield(1.11, {blueprint: true}).net !== 0.999 ||
          orderYield(0.99, {blueprint: true}) !== null ||
          orderYield(1.112, {blueprint: true}).net !== 1)
        throw Error('The game rounds blueprint tax to thousandths and requires at least one gross');
      const recipe = {inputs:[{symbol:'RESEARCH',qty:4000}],food_symbol:'KARNMIX',food_required:2000};
      const building = {food_discount:-0.07, order_recipes:{'TOWER.L3':recipe}};
      const costs = orderCosts(building, 'Mountain', 'TOWER.L3', order.gross, 0);
      if (Math.abs(costs.get('RESEARCH') - 4480) > 1e-8 || Math.abs(costs.get('KARNMIX') - 2240) > 1e-8)
        throw Error('Use full recipe food costs for blueprint orders');
      if (orderYield(1, {targetNet:true}).gross !== 2)
        throw Error('Ordinary orders retain their existing gross quantity behavior');
    """, entry=entry)


def test_active_order_validation_accepts_only_the_expected_blueprint_wire_shape():
    entry = Path(__file__).parents[2] / "ceres/static/transaction-queue.js"
    run_in_module_context(r"""
      const identity = 'ceres/1.12.24';
      const order = {plot_id:109061, symbol:'TOWER.L3', qty:1.12, time_crystals:0, n:'0123456789', app:identity,
        source_region_uid:'PR-CEF-65', max_end_date:'2026-12-24T16:00:16.766Z'};
      const validate = body => isActiveWorkOrder('alice', [['custom_json', {
        id:'sm_place_work_order', required_auths:['alice'], required_posting_auths:[], json:JSON.stringify(body),
      }]], identity);
      if (!validate(order) || validate({...order, dest_region_uid:'PR-BRL-41'}) ||
          validate({...order, qty:1.1201}) || validate({...order, symbol:'IBAR'}) || validate({...order, app:'not-ceres'})) {
        throw Error('The active signer must use the reviewed fractional blueprint payload only');
      }
    """, entry=entry)


def test_a_placed_order_is_followed_from_the_wallet_to_the_result():
    entry = Path(__file__).parents[2] / "ceres/static/worksite.js"
    source = read_entry_source(entry).replace(
        "async function confirmBuildingOperation(row) {",
        "globalThis.setPlaceOrderReview = review => { BUILDING_ACTION_REVIEW = review; };\n"
        "async function confirmBuildingOperation(row) {",
        1,
    )
    run_in_module_context(r"""
    (async () => {
      const row = {deed_uid:'foundry'};
      const note = {textContent:'', dataset:{}};
      // The box is drawn as HTML; these read what it says.
      const panel = {hidden:true, innerHTML:''};
      const text = pattern => (panel.innerHTML.match(pattern) || [])[1] ?? '';
      const title = () => text(/<h3>(.*?)<\/h3>/), detail = () => text(/<p>(.*?)<\/p>/), tone = () => text(/data-tone="(\w+)"/);
      const step = () => text(/<li aria-current="step">.*?<\/span>([^<]+)/), done = () => (panel.innerHTML.match(/<li class="is-done">/g) || []).length;
      const overlay = {hidden:false, dataset:{deedUid:'foundry'},
        querySelector: selector => selector === '[data-order-signing]' ? panel : note};
      document.getElementById = () => overlay;
      const operations = [['custom_json', {id:'sm_land_create_work_order', json:'{"deed_uid":"foundry"}'}]];
      const payload = {key_tier:'Active', account:'alice', chunks:[{operations}]};
      const review = {row, payload, body:{action:'place', symbol:'IBAR', qty:5}};
      setPlaceOrderReview(review);
      fetchBuildingPreview = async () => payload;
      showOrderFunding = () => true;
      setConfirmationBannerState = () => { throw Error('A Place Order must never open the global pill'); };
      let walletState = 'declined';
      requestBroadcastThroughGate = async () => {
        if (!/^Approve the order (in your wallet|on your phone)/.test(title()) || step() !== 'Approve' || tone() !== 'wait') throw Error('Missing inline wallet state');
        if (walletState === 'declined') throw Error('Wallet declined. Nothing was sent.');
        if (walletState === 'ambiguous') throw Object.assign(Error('Checking broadcast'), {ambiguousBroadcast:true});
        return {txId:'tx'};
      };
      confirmAction = async ({ txId, onUpdate }) => {
        const accepted = walletState !== 'ambiguous';
        const expected = accepted ? 'Order sent' : 'Checking whether the order was sent';
        if (overlay.hidden || !title().includes(expected) || step() !== 'Game confirms' || done() !== 2 || txId !== (accepted ? 'tx' : null)) {
          throw Error('Missing inline state while confirming the wallet result');
        }
        onUpdate({state:'pending', message:'Checking the game…'});
        if (!title().includes(expected) || !detail().startsWith('Checking the game.')) {
          throw Error('Missing inline confirmation progress');
        }
        if (walletState === 'refused') return {state:'refused', txId:'tx', result:{op_outcomes:[{outcome:'refused', error:'Game refused this order'}]}};
        return {state:'confirmed', txId:'tx'};
      };
      invalidateWorkOrderQueues = () => {};
      refreshWorkOrderQueue = async () => [];
      refreshConfirmedPlot = async () => {};
      rememberWorkOrder = () => {};
      updateOrderCosts = () => {};
      balancesChanged = () => {};
      closeWorksiteModal = () => { throw Error('The result must stay on the screen'); };
      const toasts = [];
      stageToast = (message, bad) => toasts.push([message, bad]);
      await confirmBuildingOperation(row);
      if (step() !== 'Approve' || !detail().includes('Nothing was sent') || tone() !== 'bad' || !panel.innerHTML.includes('Back to the order')) {
        throw Error('Missing inline wallet decline');
      }
      walletState = 'refused';
      setPlaceOrderReview(review);
      await confirmBuildingOperation(row);
      if (step() !== 'Game confirms' || title() !== 'The game refused the order' || detail() !== 'Game refused this order' || tone() !== 'bad') {
        throw Error('Missing inline game refusal');
      }
      for (const state of ['ambiguous', 'accepted']) {
        walletState = state;
        setPlaceOrderReview(review);
        await confirmBuildingOperation(row);
        if (title() !== 'Work order placed' || tone() !== 'good' || done() !== 3 || !panel.innerHTML.includes('Done')) throw Error('Missing inline success');
      }
      // A failed board read after the confirmation does not turn a placed order into a failure.
      refreshConfirmedPlot = async () => { throw Error('board unavailable'); };
      setPlaceOrderReview(review);
      await confirmBuildingOperation(row);
      if (title() !== 'Work order placed' || tone() !== 'good') throw Error('A placed order was called ' + title());
      // An error after sending is never called "not sent".
      confirmAction = async () => { throw Error('connection lost'); };
      setPlaceOrderReview(review);
      await confirmBuildingOperation(row);
      if (title() !== 'The order is not confirmed yet' || tone() !== 'warn' || panel.innerHTML.includes('Back to the order')) throw Error('A sent order was called ' + title());
      // A late failure of an earlier check leaves the newer order's box alone.
      const usual = fetchBuildingPreview;
      fetchBuildingPreview = async () => { setPlaceOrderReview({...review}); throw Error('too late'); };
      setPlaceOrderReview(review);
      await confirmBuildingOperation(row);
      if (title() === 'The order could not be checked') throw Error('An old failure replaced the newer order');
      fetchBuildingPreview = usual;
      // Whoever closed the window still hears the result.
      requestBroadcastThroughGate = async () => { overlay.hidden = true; return {txId:'tx'}; };
      confirmAction = async () => ({state:'confirmed', txId:'tx'});
      setPlaceOrderReview(review);
      await confirmBuildingOperation(row);
      if (toasts.length !== 1 || !toasts[0][0].startsWith('Work order placed') || toasts[0][1]) throw Error('No result after closing: ' + JSON.stringify(toasts));
    })();
    """, entry=entry, source=source)

def test_changes_say_what_is_ready_to_claim_without_a_button_and_show_only_shortages():
    entry = Path(__file__).parents[2] / "ceres/static/order-plans.js"
    run_in_module_context(r"""
      const plots = [
        {deed_uid:'foundry', region:'PR-BRL-41', region_name:'Broken Lands East', building:{name:'Foundry'}},
      ];
      BOARD = {player:'alice', plots};
      const readyOrder = {deed_uid:'foundry', order_id:2, status:1, quantity:25};
      const burningOrder = {deed_uid:'foundry', order_id:3, status:2, quantity:25, eta_seconds:0};
      const preview = {data:{eta_seconds:0, region:'PR-BRL-41',
        funding:[{symbol:'IBAR', available:40}, {symbol:'GRAIN', available:200}],
        requirements:[{symbol:'IBAR', required:100, covered:40, producing:25, claimable:25},
          {symbol:'GRAIN', required:100, covered:100}]}, estimatedAt:1000,
        steps:[{kind:'claim', symbol:'IBAR', source:'PR-BRL-41', arrivals:[burningOrder]}]};
      const timed = materialTiming(preview);
      if (nextMaterialStep(timed).label !== 'Waiting for production' ||
          materialReadyLabel(1000, 1001) !== 'Checking incoming orders')
        throw Error('A production ETA must not imply the order is claimable');
      preview.steps[0].arrivals.push(readyOrder);
      const partial = materialTiming(preview);
      const html = missingMaterialsHtml(partial.requirements, partial.region);
      if (!html.includes('Broken Lands East') || !html.includes('Iron Bars') || !html.includes('40 / 100 on hand') ||
          !html.includes('25 on order') || !html.includes('25 ready to claim') || html.includes('<button') || !html.includes('10 missing') || html.includes('Grain'))
        throw Error('Show only the materials that are still short');
    """, entry=entry)

def test_plot_shows_only_unsigned_blueprint_plans_and_orders():
    entry = Path(__file__).parents[2] / "ceres/static/order-plans.js"
    run_in_module_context(r"""
      const row = {deed_uid:'tower', terrain:'Mountain', building:{name:'Runology Tower', level:2}};
      BOARD = {player:'alice', plots:[row]};
      const plan = {id:'plan', deedUid:'tower', kind:'order', body:{symbol:'TOWER.L3', qty:2}};
      const sent = {...plan, id:'sent', submission:{txId:'tx'}, body:{symbol:'TOWER.L4'}};
      const draft = {...plan, id:'draft', body:{symbol:'TOWER.L2'}};
      localStorage.setItem('ceres.order-plans.v1:alice', JSON.stringify({
        goals:[plan, {...plan, id:'elsewhere', deedUid:'other'}],
        drafts:[draft, sent, {...draft, id:'resource', body:{symbol:'RESEARCH'}}],
      }));
      const selected = stagedBlueprintOrder(row);
      if (selected?.id !== 'draft' || selected.group !== 'drafts' || selected.building.level !== 2)
        throw Error('Show the latest unsigned blueprint on its source plot');
      const saved = readOrderPlans();
      localStorage.setItem('ceres.order-plans.v1:alice', JSON.stringify({
        ...saved, drafts: saved.drafts.filter(item => item.id !== 'draft'),
      }));
      const planOverlay = stagedBlueprintOrder(row);
      if (planOverlay?.id !== 'plan' || planOverlay.building.level !== 3 ||
          planOverlay.label !== 'Runology Tower III' || row.building.level !== 2)
        throw Error('Show saved blueprint art without changing the live building');
    """, entry=entry)
