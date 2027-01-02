"""A pool position divided over the regions its deposits came from (maintainer 2026-12-27)."""
import json
from decimal import Decimal

import pytest

from ceres import pool_regions as pr

NOW = 1_798_000_000.0
A, B = "PR-BRL-41", "PR-CEF-65"


def row(index, op=None, *, player="alice", when="2026-06-01T00:00:00", tx=None, part=0):
    body = {"id": "sm_land_operation", "json": json.dumps(op or {"op": "harvest_all"}), "required_posting_auths": [player], "required_auths": []}
    return [index, {"timestamp": when, "trx_id": tx or f"tx{index}", "op_in_trx": part, "op": ["custom_json", body]}]


def add(symbol, region, resource, dec):
    return {"op": "add_liquidity", "resource_symbol": symbol, "region_uid": region, "resource_amount": resource, "dec_amount": dec, "shares_out": 0}


def remove(symbol, region, part):
    return {"op": "remove_liquidity", "resource_symbol": symbol, "region_uid": region, "resource_amount": 0, "dec_amount": 0, "shares_out": part}


class Chain:
    def __init__(self, rows, refused=()):
        self.rows, self.refused, self.starts, self.asked = rows, set(refused), [], []

    def page(self, player, start):
        self.starts.append(start)
        end = len(self.rows) - 1 if start < 0 else start
        return pr.checked_rows(self.rows[max(0, end - pr.PAGE + 1):end + 1], start)

    def verdict(self, tx):
        self.asked.append(tx)
        return {"success": tx not in self.refused}

    def ask(self, folder, positions, now=NOW, clock=lambda: 0.0):
        return pr.shares_by_region(folder, "alice", positions, page=self.page, verdict=self.verdict, clock=clock, now=now)


def position(resource, dec):
    return {"resource_amount": str(resource), "dec_amount": str(dec), "shares": "1"}


def test_the_position_is_divided_by_where_the_deposits_came_from(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 300, 300)), row(1, add("WOOD", B, 100, 100)), row(2, add("GRAIN", B, 50, 50))])
    found = chain.ask(tmp_path, {"WOOD": position(404, 404), "GRAIN": position(50, 50)})
    assert found == {"done": True, "shares": {"WOOD": {A: "0.750000", B: "0.250000"}, "GRAIN": {B: "1.000000"}}, "whole": ["WOOD", "GRAIN"]}


def test_a_withdrawal_lowers_every_region_and_a_full_one_starts_again(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 900, 900)), row(1, remove("WOOD", B, 1)), row(2, add("WOOD", A, 100, 100)), row(3, add("WOOD", B, 100, 100)),
                   row(4, remove("WOOD", B, 0.5)), row(5, add("WOOD", B, 100, 100))])
    assert chain.ask(tmp_path, {"WOOD": position(200, 200)})["shares"]["WOOD"] == {A: "0.250000", B: "0.750000"}


def test_refused_foreign_and_other_operations_do_not_count(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100)), row(1, add("WOOD", B, 100, 100)), row(2, add("WOOD", B, 100, 100), player="player0012"),
                   row(3, {"op": "swap_tokens", "region_uid": B})], refused={"tx1"})
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["shares"]["WOOD"] == {A: "1.000000"}


def test_deposits_that_do_not_explain_the_position_show_nothing(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100))])
    assert chain.ask(tmp_path, {"WOOD": position(500, 500)}) == {"done": True, "shares": {}, "whole": []}
    assert Chain([row(0)]).ask(tmp_path / "other", {"WOOD": position(5, 5)}) == {"done": True, "shares": {}, "whole": []}


def test_no_position_reads_nothing(tmp_path):
    chain = Chain([row(0)])
    assert chain.ask(tmp_path, {"WOOD": position(0, 0)}) == {"done": True, "shares": {}, "whole": []} and chain.starts == []


def test_a_long_history_goes_on_where_the_last_call_stopped_and_is_then_remembered(tmp_path):
    rows = [row(i) for i in range(9000)]
    rows[10], rows[8990] = row(10, add("WOOD", A, 100, 100)), row(8990, add("WOOD", B, 100, 100))
    chain, ticks = Chain(rows), iter(range(0, 10_000, 4))
    calls = [chain.ask(tmp_path, {"WOOD": position(200, 200)}, clock=lambda: next(ticks)) for _ in range(4)]
    assert calls[0] == {"done": False, "shares": {}, "whole": []}
    assert calls[-1] == {"done": True, "shares": {"WOOD": {A: "0.500000", B: "0.500000"}}, "whole": ["WOOD"]}
    back = [start for start in chain.starts if start >= 0]
    assert len(back) == len(set(back)), "a page was read twice"
    rows.append(row(9000, add("WOOD", A, 200, 200)))
    chain.starts.clear(), chain.asked.clear()
    assert chain.ask(tmp_path, {"WOOD": position(400, 400)}, now=NOW + 60)["shares"]["WOOD"] == {A: "0.750000", B: "0.250000"}
    assert chain.starts == [-1] and chain.asked == ["tx9000"]


def test_a_gap_since_the_last_visit_is_read_without_holes(tmp_path):
    rows = [row(0, add("WOOD", A, 100, 100))]
    chain = Chain(rows)
    chain.ask(tmp_path, {"WOOD": position(100, 100)})
    rows += [row(i) for i in range(1, 3500)]
    rows[1200] = row(1200, add("WOOD", B, 100, 100))
    assert chain.ask(tmp_path, {"WOOD": position(200, 200)}, now=NOW + 60)["shares"]["WOOD"] == {A: "0.500000", B: "0.500000"}


def test_an_unanswered_lookup_is_asked_again(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100))])
    good, chain.verdict = chain.verdict, lambda tx: (_ for _ in ()).throw(OSError("down"))
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)}) == {"done": False, "shares": {}, "whole": []}
    chain.verdict = good
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["done"] is True


def test_a_failed_read_keeps_what_is_known(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100))])
    known = chain.ask(tmp_path, {"WOOD": position(100, 100)})

    def down(player, start):
        raise pr.Unavailable("history page")
    chain.page = down
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)}, now=NOW + 60) == {**known, "done": False}
    assert chain.ask(tmp_path / "new", {"WOOD": position(100, 100)}) == {"done": False, "shares": {}, "whole": []}


@pytest.mark.parametrize("rows,start", [([], -1), ([row(1), row(3)], 3), ([row(1), row(2)], 5), ("no", -1), ([[1, {}]], 1)])
def test_a_page_with_a_gap_is_refused(rows, start):
    with pytest.raises(pr.Unavailable):
        pr.checked_rows(rows, start)


def test_the_file_is_deleted_with_the_players_other_cached_game_data():
    from ceres.retention import SNAPSHOT_PATTERNS
    assert "pool-regions-{p}.json" in SNAPSHOT_PATTERNS
    assert pr._path("x", "alice").name == "pool-regions-alice.json"
    assert pr._amount("NaN") is None and pr._amount("2") == Decimal(2)


def test_the_cards_show_each_regions_part():
    from pathlib import Path
    from tests.ceres.test_wallet_window_moves_and_pool_plan import run_in_module_context
    run_in_module_context("""
const wallet = (shares, whole = ['WOOD']) => ({ pool: { positions: { WOOD: { shares: '9', resource_amount: '98119' }, IRON: { shares: '0' } } }, poolRegions: shares && { shares, whole } });
const text = (w, uid = 'A') => regionPoolAmount('WOOD', w, uid)?.text;
if (text(wallet({ WOOD: { A: '0.75', B: '0.25' } })) !== '≈ 73,589') throw new Error(text(wallet({ WOOD: { A: '0.75', B: '0.25' } })));
if (text(wallet({ WOOD: { A: '1.000000' } })) !== '98,119') throw new Error('one region holds it all, so it is exact');
if (text(wallet({ WOOD: { A: '1.000000' } }), 'B') !== '0') throw new Error('a region without deposits has 0');
const early = wallet({ WOOD: { A: '1.000000' } }, []);
if (text(early) !== '≈ 98,119' || text(early, 'B') !== '≈ 0') throw new Error('not read back to the start: nothing is exact');
if (text(wallet({})) !== '—' || text(wallet(null)) !== '—' || text({ ...wallet(null), poolRegionsBusy: true }) !== '…') throw new Error('unknown is never 0');
if (regionPoolAmount('IRON', wallet({}), 'A') !== null) throw new Error('no position, no line');
""", entry=Path(__file__).resolve().parents[2] / "ceres/static/wallet-window.js")


def test_a_small_older_deposit_that_was_not_read_is_not_ruled_out(tmp_path):
    rows = [row(i) for i in range(3000)]
    rows[5], rows[2990] = row(5, add("WOOD", A, 3900, 3900)), row(2990, add("WOOD", B, 100000, 100000))
    assert Chain(rows).ask(tmp_path, {"WOOD": position(103900, 103900)}) == {"done": True, "shares": {"WOOD": {B: "1.000000"}}, "whole": []}


def test_a_deposit_without_an_answer_hides_the_division(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100)), row(1, add("WOOD", B, 55, 55))])
    good = chain.verdict
    chain.verdict = lambda tx: good(tx) if tx == "tx0" else (_ for _ in ()).throw(OSError("down"))
    assert chain.ask(tmp_path, {"WOOD": position(155, 155)}) == {"done": False, "shares": {}, "whole": []}


def test_each_operation_of_one_transaction_has_its_own_answer(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100), tx="t"), row(1, add("WOOD", B, 100, 100), tx="t", part=1)], refused={"t"})
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["shares"]["WOOD"] == {B: "1.000000"}
    assert sorted(chain.asked) == ["t", "t-1"]


def test_many_lookups_stop_when_the_time_is_up_and_go_on_later(tmp_path):
    chain, ticks = Chain([row(i, add("WOOD", A, 1, 1)) for i in range(100)]), [0.0]
    good = chain.verdict

    def slow(tx):
        ticks[0] += 0.5
        return good(tx)
    chain.verdict = slow
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)}, clock=lambda: ticks[0])["done"] is False
    assert len(chain.asked) <= 16
    for _ in range(10):
        found = chain.ask(tmp_path, {"WOOD": position(100, 100)}, clock=lambda: ticks[0])
    assert found["done"] is True and len(chain.asked) == 100


def test_a_balance_that_lags_behind_does_not_start_a_long_look_back(tmp_path):
    from datetime import datetime, timezone
    fresh = datetime.fromtimestamp(NOW + 50, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    rows = [row(i) for i in range(20000)]
    rows[19990] = row(19990, add("WOOD", A, 100, 100))
    chain = Chain(rows)
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["done"] is True
    rows.append(row(20000, add("WOOD", B, 300, 300), when=fresh))
    chain.starts.clear()
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)}, now=NOW + 60) == {"done": False, "shares": {}, "whole": []}
    assert chain.starts == [-1]
    assert chain.ask(tmp_path, {"WOOD": position(400, 400)}, now=NOW + 90)["shares"]["WOOD"] == {A: "0.250000", B: "0.750000"}
    chain.starts.clear()
    assert chain.ask(tmp_path, {"WOOD": position(50, 50)}, now=NOW + 5000) == {"done": True, "shares": {}, "whole": []}
    assert chain.starts == [-1], "more is known than the position holds: older pages cannot help"


def test_absurd_amounts_are_ignored(tmp_path):
    chain = Chain([row(0, add("WOOD", A, "9e999999", "9e999999")), row(1, add("WOOD", B, 100, 100))])
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["shares"]["WOOD"] == {B: "1.000000"}


def test_only_a_few_histories_are_read_at_the_same_time(tmp_path):
    chain = Chain([row(0, add("WOOD", A, 100, 100))])
    for _ in range(pr.LOOK_BACKS):
        assert pr._running.acquire(blocking=False)
    try:
        assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["done"] is False and chain.starts == []
    finally:
        for _ in range(pr.LOOK_BACKS):
            pr._running.release()
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["done"] is True
    for _ in range(pr.LOOK_BACKS):
        pr._running.acquire()
    try:
        assert chain.ask(tmp_path, {"WOOD": position(100, 100)}) == {"done": False, "shares": {"WOOD": {A: "1.000000"}}, "whole": ["WOOD"]}
    finally:
        for _ in range(pr.LOOK_BACKS):
            pr._running.release()


def test_one_lookup_without_an_answer_does_not_stop_the_other_resources(tmp_path):
    rows = [row(i) for i in range(6000)]
    rows[5], rows[5990] = row(5, add("WOOD", A, 100, 100)), row(5990, add("GRAIN", B, 100, 100))
    chain = Chain(rows)
    good = chain.verdict
    chain.verdict = lambda tx: good(tx) if tx != "tx5990" else (_ for _ in ()).throw(OSError("down"))
    want = {"WOOD": position(100, 100), "GRAIN": position(100, 100)}
    assert chain.ask(tmp_path, want) == {"done": False, "shares": {"WOOD": {A: "1.000000"}}, "whole": ["WOOD"]}
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["done"] is True, "a resource without a position does not matter"


@pytest.mark.parametrize("part", [0.1, 0.25, 0.6])
def test_a_withdrawal_that_the_balance_does_not_show_yet_reads_no_older_pages(tmp_path, part):
    from datetime import datetime, timezone
    rows = [row(i) for i in range(20000)]
    rows[19990] = row(19990, add("WOOD", A, 100, 100))
    chain = Chain(rows)
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)})["done"] is True
    rows.append(row(20000, remove("WOOD", A, part), when=datetime.fromtimestamp(NOW + 50, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")))
    chain.starts.clear()
    assert chain.ask(tmp_path, {"WOOD": position(100, 100)}, now=NOW + 60)["done"] is False and chain.starts == [-1]


def test_a_slow_newest_page_does_not_stop_the_look_back(tmp_path):
    rows = [row(i) for i in range(9000)]
    rows[10] = row(10, add("WOOD", A, 100, 100))
    chain, ticks = Chain(rows), [0.0]
    good = chain.page

    def slow(player, start):
        ticks[0] += 7
        return good(player, start)
    chain.page = slow
    calls = [chain.ask(tmp_path, {"WOOD": position(100, 100)}, clock=lambda: ticks[0], now=NOW + 7 * n)["done"] for n in range(6)]
    assert calls[-1] is True


def test_an_old_lookup_leaves_the_short_read_cache_alone(monkeypatch):
    from praetoria import singleflight, transport
    emptied = []
    monkeypatch.setattr(singleflight, "forget_recent", lambda: emptied.append(1))
    monkeypatch.setattr(transport.FixedGetTransport, "_dispatch_json", lambda self, *a: transport.ResponseData({"trx_info": {"success": True}}, "", 1, None))
    assert pr._verdict("a" * 40) == {"success": True} and emptied == []
    transport.FixedGetTransport().get_json("https://api.splinterlands.com/transactions/lookup?trx_id=a")
    assert emptied == [1]


def test_a_file_without_a_board_read_expires_too(tmp_path):
    import os
    from ceres.retention import purge_stale_caches
    folder = tmp_path / "snapshots"
    folder.mkdir()
    old, new = folder / "pool-regions-alice.json", folder / "pool-regions-bob.json"
    old.write_text("{}"), new.write_text("{}")
    os.utime(old, (1, 1))
    purge_stale_caches(tmp_path)
    assert not old.exists() and new.exists()


def test_the_route_asks_for_land_resources_only(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from ceres import routes_wallet as wallet
    from ceres.app import create_app
    from ceres.config import CeresConfig
    row_of = {"shares": "1", "resource_amount": "5", "dec_amount": "5"}
    seen = []
    monkeypatch.setattr(wallet, "_balances", lambda player: [])
    monkeypatch.setattr(wallet, "recent", lambda key, read, ttl: {})
    monkeypatch.setattr(wallet, "pool_section", lambda rows, pools: {"positions": {"WOOD": row_of, "SPS": row_of, "VOUCHER": row_of}})
    monkeypatch.setattr(wallet.pool_regions, "shares_by_region", lambda folder, player, rows: seen.append((player, list(rows))) or {"done": True, "shares": {}, "whole": []})
    with TestClient(create_app(CeresConfig(root=tmp_path))) as client:
        answer = client.get("/api/wallet/pool-regions?player=alice")
        assert answer.json() == {"player": "alice", "done": True, "shares": {}, "whole": []} and seen == [("alice", ["WOOD"])]
        assert client.get("/api/wallet/pool-regions?player=../x").status_code in (400, 422)
        monkeypatch.setattr(wallet, "_balances", lambda player: (_ for _ in ()).throw(OSError("down")))
        assert client.get("/api/wallet/pool-regions?player=alice").status_code == 502


def test_the_page_asks_until_done_and_draws_only_the_pool_view():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run(["node", "--experimental-vm-modules", "tests/ceres/pool-regions-page.mjs"], cwd=root, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
