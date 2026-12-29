"""Owner 2026-12-27: a wallet request never holds the wallet for ever. A request the phone let run out says so and is offered
again after the history check; an old SPS sale is looked up by date, and one whose SPS was never sent ends."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from ceres import harvest_routing_bridge as bridge
from ceres import routes_wallet_lp as lp_routes
from ceres import wallet_lp_operations as operations
from tests.ceres.test_settle_loop import _run
from tests.ceres.test_audit_fixes import PLAYER, _app, _info
from tests.ceres.test_round1_flows import OPS, run
from tests.ceres.test_round3_flows import EXPIRED_HIVEAUTH

TX, FUND, PAID = "c" * 40, "d" * 40, "e" * 40
SOLD = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%S")


def _sale(monkeypatch, sold=SOLD):
    expected = operations.sell(PLAYER, "", "SPS", 5, 30, "2.5")["payload"]
    effects = {"external_swap_required": True, "pending_swap_id": 777, "pending_external_amount": 5, "external_transfer_account": "player0025", "resource": "SPS"}
    monkeypatch.setattr(lp_routes, "lookup_trx_info", lambda getter, trx: {**_info(TX, expected, effects), "created_date": _stamp(sold) + ".000Z"})
    monkeypatch.setattr(bridge, "settle", lambda *args, **kwargs: {"state": "settling"})
    return {"tx_id": TX, "nonce": expected["n"], "kind": "swap_sell", "expected_payload": expected, "resolve": True}


def _own_history(monkeypatch, first, reached=True, index=timedelta(days=2), gap=0):
    """Two pages without the transfer; the older one reaches back past the sale only when `reached`. `index`: how long after the sale
    the player's newest row is."""
    seen = []
    def history(account, start):
        seen.append(start)
        when = first + index if start == -1 else first - timedelta(minutes=1) if reached else first + timedelta(minutes=5)
        return [[(400 if start == -1 else start) - gap * (start != -1), {"timestamp": _stamp(when), "trx_id": "f" * 40, "op": ["vote", {}]}]]
    monkeypatch.setattr(bridge, "_history", history)
    return seen


def _ask(tmp_path, body):
    with TestClient(_app(tmp_path)) as client:
        return client.post("/api/wallet/lp/settle", json=body).json()


def test_a_sale_whose_sps_was_never_sent_is_over(monkeypatch, tmp_path):
    body = _sale(monkeypatch)
    seen = _own_history(monkeypatch, SOLD)
    assert _ask(tmp_path, body) == {"status": "unfunded"} and len(seen) == 2


@pytest.mark.parametrize("behind", [timedelta(minutes=-30), timedelta(minutes=60)], ids=["before_the_sale", "before_the_transfer_expired"])
def test_a_hive_history_that_lags_proves_nothing(monkeypatch, tmp_path, behind):
    """Review 2026-12-27: without a newest edge, a lagging history index turned a sent transfer into "never sent"."""
    body = _sale(monkeypatch)
    _own_history(monkeypatch, SOLD, index=behind)
    assert _ask(tmp_path, body)["status"] == "settling"


def test_an_unreadable_or_slow_history_is_no_answer(monkeypatch, tmp_path):
    body = _sale(monkeypatch)
    def down(account, start):
        raise lp_routes.routing.RoutingError("Bridge history could not be read")
    monkeypatch.setattr(bridge, "_history", down)
    assert _ask(tmp_path, body)["unavailable"] is True
    seen = _own_history(monkeypatch, SOLD)
    monkeypatch.setattr(lp_routes, "RESOLVE_BUDGET_S", 0)
    assert _ask(tmp_path, body)["unavailable"] is True and not seen


def test_a_transfer_found_on_the_way_is_kept_when_the_payment_cannot_be_read(monkeypatch, tmp_path):
    body = _sale(monkeypatch)
    monkeypatch.setattr(lp_routes, "funding_since", lambda *args: (FUND, True))
    def down(*args, **kwargs):
        raise lp_routes.routing.RoutingError("Hive history took too long to read")
    monkeypatch.setattr(bridge, "settle_at", down)
    answer = _ask(tmp_path, body)
    assert answer["unavailable"] is True and answer["funding_tx"] == FUND


def test_a_gap_between_two_history_pages_proves_nothing(monkeypatch, tmp_path):
    body = _sale(monkeypatch)
    _own_history(monkeypatch, SOLD, gap=7)
    assert _ask(tmp_path, body)["status"] == "settling"


def test_an_unfinished_history_read_proves_nothing(monkeypatch, tmp_path):
    body = _sale(monkeypatch)
    seen = _own_history(monkeypatch, SOLD, reached=False)
    monkeypatch.setattr(lp_routes, "FUNDING_PAGES", 3)
    assert _ask(tmp_path, body)["status"] == "settling" and len(seen) == 3


@pytest.mark.parametrize("asked", [False, True], ids=["young_sale", "transfer_asked_just_now"])
def test_a_transfer_that_can_still_arrive_is_waited_for(monkeypatch, tmp_path, asked):
    now = datetime.now(timezone.utc)
    sold = SOLD if asked else now - timedelta(minutes=30)
    body = _sale(monkeypatch, sold)
    _own_history(monkeypatch, sold)
    assert _ask(tmp_path, {**body, **({"funding_asked_at": now.isoformat()} if asked else {})})["status"] == "settling"


@pytest.fixture
def pool_history(monkeypatch):
    """16,000 operations of the pool account, unevenly spread; the payment is row 7,001, far outside the newest pages."""
    start = SOLD - timedelta(minutes=7000)
    reads, windows = [], []
    def when(index):
        return start + timedelta(minutes=index if index <= 7100 else 7100 + (index - 7100) * 0.4)
    def history(account, cursor):
        reads.append(cursor)
        end = 16000 if cursor < 0 else cursor
        return [[index, {"timestamp": _stamp(when(index))}] for index in range(max(0, end - 100), end + 1)]
    def settle(player, step, older=False):
        windows.append(step["bridge_next_start"])
        return {"state": "confirmed", "bridge_transaction_id": PAID} if windows[-1] - 100 <= 7001 <= windows[-1] else {"state": "settling"}
    monkeypatch.setattr(bridge, "_history", history)
    monkeypatch.setattr(bridge, "settle", settle)
    monkeypatch.setattr(bridge, "_DATED", {})
    return reads, windows


STEP = {"game_result": {"result": {"data": {"external_transfer_account": "player0025"}}}}


def test_an_old_payment_is_found_by_its_date(pool_history):
    reads, windows = pool_history
    assert bridge.settle_at(PLAYER, STEP, SOLD)["bridge_transaction_id"] == PAID
    assert len(reads) <= 8 and len(windows) <= 4


def test_a_search_that_ran_out_of_time_goes_on_where_it_stopped(pool_history, monkeypatch):
    """Hive took 4 to 7 seconds a read on 2026-12-27: three reads used up the time, and every retry began again."""
    reads, _ = pool_history
    left = []
    def three_reads(deadline):
        left.append(1)
        if len(left) > 3:
            raise bridge.routing.RoutingError("Hive history took too long to read")
    monkeypatch.setattr(bridge, "in_time", three_reads)
    for attempt in range(5):
        left.clear()
        try:
            assert bridge.settle_at(PLAYER, STEP, SOLD)["bridge_transaction_id"] == PAID
            break
        except bridge.routing.RoutingError:
            continue
    else:
        raise AssertionError(f"never finished: {reads}")
    assert attempt and reads.count(-1) == 1


def test_a_search_that_does_not_reach_the_date_says_so(pool_history, monkeypatch):
    """Review 2026-12-27: after its last turn it read a page far from the date and answered "no payment"."""
    monkeypatch.setattr(bridge, "range", lambda n: [] if n == 17 else range(n), raising=False)
    monkeypatch.setattr(bridge, "_DATED", {"player0025": {9000: SOLD + timedelta(days=1)}})
    with pytest.raises(bridge.routing.RoutingError):
        bridge.settle_at(PLAYER, STEP, SOLD)


def test_remembered_rows_that_contradict_each_other_are_forgotten(pool_history, monkeypatch):
    monkeypatch.setattr(bridge, "_DATED", {"player0025": {9000: SOLD - timedelta(days=1), 500: SOLD + timedelta(days=1)}})
    with pytest.raises(bridge.routing.RoutingError):
        bridge.settle_at(PLAYER, STEP, SOLD)
    assert bridge.settle_at(PLAYER, STEP, SOLD)["bridge_transaction_id"] == PAID


def test_a_payment_that_never_came_ends_the_search(monkeypatch):
    monkeypatch.setattr(bridge, "_DATED", {})
    monkeypatch.setattr(bridge, "_history", lambda account, cursor: [[0, {"timestamp": _stamp(SOLD)}], [50, {"timestamp": _stamp(SOLD + timedelta(days=1))}]])
    monkeypatch.setattr(bridge, "settle", lambda *args, **kwargs: {"state": "settling"})
    step = {"game_result": {"result": {"data": {"external_transfer_account": "player0025"}}}}
    assert bridge.settle_at(PLAYER, step, SOLD)["state"] == "settling"


CARD = r"""
const sale = minutes => ({ kind: 'swap_sell', pay: 'SPS', receive: 'DEC', input: 600, output: null, nonce: 'ab'.repeat(8), tx_id: 'a'.repeat(40), payload: {}, signed_at: new Date(Date.now() - minutes * 60000).toISOString() });
const answers = list => { let n = 0; globalThis.fetch = async (url, options) => { const next = list[Math.min(n++, list.length - 1)]; if (!next) throw Error('down');
  return { ok: true, status: 200, json: async () => next(JSON.parse(options.body)) }; }; };
const until = async done => { for (let i = 0; i < 400 && !done(); i++) await new Promise(r => realSetTimeout(r, 5)); };
"""


@pytest.mark.parametrize("answer, words", [
    ("{ status: 'unfunded' }", "was not sent to the pool"),
    ("{ status: 'settling' }", "The wallet is free again"),
], ids=["never_sent", "never_paid"])
def test_an_old_sale_frees_the_wallet(answer, words):
    _run(CARD + f"""
answers([body => {{ if (!body.resolve) return {{ status: 'settling' }}; return {answer}; }}]);
Object.assign(st, {{ stage: 'settling', receipt: {{ ...sale(3 * 24 * 60), funding_tx: {"null" if "unfunded" in answer else "'c'.repeat(40)"} }} }});
resumeSwapChecks(ctx);
await until(() => st.stage === 'edit');
if (st.stage !== 'edit' || st.receipt || !st.lpNote.includes({words!r})) throw Error(st.stage + ' ' + st.lpNote);
process.exit(0);
""")


def test_an_unreadable_history_neither_ends_nor_forgets_a_sale():
    _run(CARD + """
answers([body => ({ status: 'settling', unavailable: true, note: 'down' }), body => ({ status: 'settling', unavailable: true }), body => ({ status: 'settled', received: [{ symbol: 'DEC', amount: '3133.395' }] })]);
Object.assign(st, { stage: 'settling', receipt: { ...sale(3 * 24 * 60), funding_tx: 'c'.repeat(40) } });
resumeSwapChecks(ctx);
await until(() => st.stage !== 'settling');
if (st.stage !== 'done') throw Error('ended without an answer: ' + st.stage + ' ' + st.lpNote);
process.exit(0);
""")


def test_a_parked_sale_is_not_dropped_on_an_unreadable_history():
    _run(CARD + """
const key = 'ceres:wallet-lp-parked:v1:alice:' + symbol, week = 8 * 24 * 3600 * 1000;
localStorage.setItem(key, JSON.stringify([{ at: Date.now() - week, receipt: { ...sale(8 * 24 * 60), funding_tx: 'c'.repeat(40) } }]));
let asked = 0;
answers([body => { asked += 1; return { status: 'settling', unavailable: true }; }]);
resumeSwapChecks(ctx);
await until(() => asked > 0); await new Promise(r => realSetTimeout(r, 30));
if (!asked || !localStorage.getItem(key) || /stopped looking/.test(st.lpNote || '')) throw Error('dropped unread, asked ' + asked + ' ' + st.lpNote);
process.exit(0);
""")


def test_a_parked_sale_that_stays_unreadable_ends_after_two_weeks_with_a_note():
    _run(CARD + """
const key = 'ceres:wallet-lp-parked:v1:alice:' + symbol;
localStorage.setItem(key, JSON.stringify([{ at: Date.now() - 15 * 24 * 3600 * 1000, receipt: { ...sale(15 * 24 * 60), funding_tx: 'c'.repeat(40) } }]));
answers([body => ({ status: 'settling', unavailable: true })]);
resumeSwapChecks(ctx);
await until(() => !localStorage.getItem(key));
if (localStorage.getItem(key) || !/could not read in two weeks/.test(st.lpNote || '')) throw Error('kept or silent: ' + st.lpNote);
process.exit(0);
""")


def test_reads_that_always_run_out_of_time_free_the_wallet():
    """Review 2026-12-27: an aborted read was not counted, so a slow service held the wallet for ever."""
    _run(CARD + """
let asked = 0, shift = 0;
const realNow = Date.now; Date.now = () => realNow() + shift;   // a clock that moves with every wait
__setConfirmerClock({ now: () => Date.now(), sleep: ms => new Promise(r => realSetTimeout(() => { shift += ms; r(); }, 1)) });
globalThis.fetch = (url, options) => new Promise((resolve, reject) => { asked += 1; options.signal.addEventListener('abort', () => reject(new Error('aborted'))); });
Object.assign(st, { stage: 'settling', receipt: { ...sale(3 * 24 * 60), funding_tx: 'c'.repeat(40) } });
resumeSwapChecks(ctx);
await until(() => st.stage === 'edit');
if (st.stage !== 'edit' || asked < 5 || !/could not read whether the pool paid/.test(st.lpNote || '')) throw Error(st.stage + ' asked ' + asked + ' ' + st.lpNote);
process.exit(0);
""")


def test_one_failed_read_does_not_end_a_paid_sale():
    _run(CARD + """
answers([null, body => ({ status: 'settled', received: [{ symbol: 'DEC', amount: '3133.395' }] })]);
Object.assign(st, { stage: 'settling', receipt: { ...sale(3 * 24 * 60), funding_tx: 'c'.repeat(40) } });
resumeSwapChecks(ctx);
await until(() => st.stage !== 'settling');
if (st.stage !== 'done' || st.receipt.output !== 3133.395) throw Error(st.stage + ' ' + st.lpNote);
process.exit(0);
""")


def test_a_timed_out_request_says_so_and_then_that_nothing_was_sent():
    out = run(f"""
{EXPIRED_HIVEAUTH}
const ops = {OPS('timeout', 1)};
const seen = [];
let final = null;
__world.scenario = {{ hiveAuthExpires: true, neverSent: true }};
const confirm = () => confirmAction({{ account: 'alice', operations: ops, onUpdate: u => seen.push([u.message || u.error, !!u.timedOut]) }}).then(r => {{ final = r; }});
BroadcastGate.broadcast('alice', ops).then(confirm, confirm);
await __advance(70000);
const during = [requestTimeout('alice', ops), confirmationState('alice', ops)?.state];
await __advance(80000);
__mark({{ during, now: requestTimeout('alice', ops), seen, final }});
""")
    assert out["during"][0]["until"] and out["during"][1] == "pending", out
    assert any("timed out on your phone" in text and "about a minute" in text and flag for text, flag in out["seen"]), out
    assert out["final"]["state"] == "never-sent" and out["final"]["timedOut"] is True and "Nothing was sent" in out["final"]["error"], out
    assert out["now"] is None, out
