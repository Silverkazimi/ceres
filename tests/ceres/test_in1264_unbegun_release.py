"""IN-1264 rounds 2 and 3: a held id-less routing claim (signing never started, or the wallet gave no id before Stop) is
freed by the server, and only when it is safe: past Hive's longest lifetime, on the server's own read of the signer's
own history back to the run's creation, once that history shows a newer own action and no copy of the operations.

Real run service, real claim, real counted head and envelope, real /api/confirm/intent (refused or recorded), real Stop,
real v2 state and run routes. Only the outside world is replaced: Hive (own-history pages, the head, get_transaction),
the game lookup, and the clock. Every bound below is written out as a number here, never taken from the code under
test (round 3, Aletheia M2)."""
import json
import logging
import threading
import time
import types
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import harvest_routing as routing
from ceres import harvest_routing_bridge, routes_confirm, routes_routing_v2, routing_runs_v2 as runs
from tests.ceres.test_routing_v2_service import _preview

PLAYER = "fixtureowner"
OTHER_TX = "1" * 40
SIGNED_TX = "a" * 40
T0 = 1_900_000_000.0          # the frozen server clock when the run is created and the bundle claimed
HIVE_LIFETIME = 3900          # 65 minutes: Hive's longest transaction lifetime plus margin, as the page promises
OPEN_RETRY = 15 * 60          # "at least 15 minutes later", as the page promises
ATTEMPT = "0123456789abcdef0123"
BLOCK_ID = "00bc614e" + "ab" * 16


def _app(root):
    app = FastAPI()
    app.include_router(routes_confirm.router)
    app.include_router(routes_routing_v2.router)
    app.state.ceres_config = types.SimpleNamespace(player=None, root=str(root), routing_kinds={"sale_dec"},
                                                   routing_offer_kinds=set(), harvest_routing_signing_enabled=True)
    return TestClient(app)


def _stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _at(monkeypatch, moment):
    monkeypatch.setattr(time, "time", lambda: moment)


def _history_of(rows, reads=None, hook=None):
    """Own-history pages exactly as condenser_api.get_account_history pages them; `reads` records each start."""
    def history(account, start):
        assert account == PLAYER
        if reads is not None:
            reads.append(start)
        if hook is not None:
            hook(start)
        last = len(rows) - 1 if start < 0 else start
        return [list(row) for row in rows[max(0, last - 100):last + 1]]
    return history


def _other(index, at):
    return [index, {"trx_id": OTHER_TX[:-4] + f"{index:04x}", "timestamp": _stamp(at),
                    "op": ["custom_json", {"id": "sm_battle", "json": "{}", "required_auths": [],
                                           "required_posting_auths": [PLAYER]}]}]


def _deep_rows(newest, copy=None, upto=None):
    """A long own history that the scan must page through and that does NOT reach index 0 within the scan: 300 old
    operations a day before the run, then (optionally) the signed copy 10 s after the claim, then 150 operations during
    the hour after it, then one at `newest`. The latest page alone reaches back only to about T0 + 1,270 s."""
    rows = [_other(i, T0 - 86400 + i) for i in range(300)]
    if copy is not None:
        for op in copy:
            rows.append([len(rows), {"trx_id": SIGNED_TX, "timestamp": _stamp(T0 + 10), "op": op}])
    for k in range(150):
        if upto is None or T0 + 20 + 25 * k < upto:        # `upto`: nothing of his from that moment on
            rows.append(_other(len(rows), T0 + 20 + 25 * k))
    rows.append(_other(len(rows), newest))
    return rows


def _claimed(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "_RUNS", {})
    _at(monkeypatch, T0)
    root = tmp_path / "data"
    root.mkdir()
    with runs.locked(root, PLAYER) as folder:
        record = runs.create(folder, PLAYER, _preview(PLAYER), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        operations = runs.claim(folder, record, bundle_id, {"sale_dec"}, True)["operations"]
    assert record["created"] == T0
    return types.SimpleNamespace(client=_app(root), root=root, run_id=record["run_id"], token=record["run_token"],
                                 bundle_id=bundle_id, operations=operations)


def _post(case, path, body=None):
    response = case.client.post(f"/api/harvest/routing/v2/{path}?player={PLAYER}",
                                json={"run_id": case.run_id, "bundle_id": case.bundle_id, **(body or {})},
                                headers={"x-run-token": case.token})
    assert response.status_code == 200, response.text
    return response.json()


def _state(case):
    return _post(case, "state")


def _stop(case):
    stopped = _post(case, "stop")
    assert stopped["bundles"][case.bundle_id]["state"] == "outcome_unknown"
    assert not stopped["bundles"][case.bundle_id].get("tx_id")
    return stopped


def _bundle(state, case):
    return state["bundles"][case.bundle_id]


def _released(state, case):
    assert _bundle(state, case)["state"] == "stopped"
    for nonce in _bundle(state, case)["claim"]["member_nonces"]:
        assert state["reservations"][nonce]["state"] == "released"


def _held(state, case, states=("claimed", "outcome_unknown")):
    assert _bundle(state, case)["state"] in set(states)
    for nonce in _bundle(state, case)["claim"]["member_nonces"]:
        assert state["reservations"][nonce]["state"] == "held"


@pytest.fixture
def unbegun(tmp_path, monkeypatch):
    """A claimed bundle whose begin the server refused (nothing recorded), then stopped: the maintainer's IN-1267 state."""
    case = _claimed(tmp_path, monkeypatch)
    refused = case.client.post(f"/api/confirm/intent?player={PLAYER}",
                               json={"operations": case.operations, "attempt": "not-an-attempt", "event": "begin", "staged": "none"})
    assert refused.status_code == 422                    # the begin was refused: no attempt exists
    _stop(case)
    return case


@pytest.fixture
def begun(tmp_path, monkeypatch):
    """Round 3 (M1), the common path: counted head, server-bound sign-only envelope (expires T0 + 600), a recorded
    begin, the wallet answers at T0 + 20 without any transaction id, then Stop."""
    case = _claimed(tmp_path, monkeypatch)
    monkeypatch.setattr(runs.chain_verify, "_http_rpc_call", lambda node, method, params: {
        "head_block_number": 12_345_678, "head_block_id": BLOCK_ID, "time": _stamp(T0)})
    _post(case, "head")
    transaction = {"ref_block_num": 12_345_678 & 65535,
                   "ref_block_prefix": int.from_bytes(bytes.fromhex(BLOCK_ID[8:16]), "little"),
                   "expiration": _stamp(T0 + 600), "operations": case.operations, "extensions": []}
    bound = _post(case, "envelope", {"transaction": transaction})
    assert _bundle(bound, case)["verified_envelope_expiry"] == T0 + 600
    begin = case.client.post(f"/api/confirm/intent?player={PLAYER}",
                             json={"operations": case.operations, "attempt": ATTEMPT, "event": "begin", "staged": "none"})
    assert begin.status_code == 200, begin.text
    _at(monkeypatch, T0 + 20)
    answered = case.client.post(f"/api/confirm/intent?player={PLAYER}",
                                json={"operations": case.operations, "attempt": ATTEMPT, "event": "answered",
                                      "begin_token": begin.json()["begin_token"]})
    assert answered.status_code == 200, answered.text
    assert routes_confirm.ledger_has_attempt(types.SimpleNamespace(app=case.client.app), PLAYER, case.operations)
    _stop(case)
    return case


# Not begun (round 2), with independent bounds (round 3, M2)

def test_unbegun_claim_is_held_until_exactly_65_minutes_after_the_claim_then_freed(unbegun, monkeypatch):
    reads = []
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(_deep_rows(T0 + HIVE_LIFETIME + 50), reads))
    _at(monkeypatch, T0 + HIVE_LIFETIME - 1)
    _held(_state(unbegun), unbegun)
    assert reads == []                                     # inside Hive's lifetime nothing is read and nothing freed
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    after = _state(unbegun)
    assert reads
    _released(after, unbegun)
    assert after["state"] == "stopped"


def test_the_scan_reaches_back_to_the_run_creation_so_an_early_signed_copy_is_found(unbegun, monkeypatch):
    reads = []
    rows = _deep_rows(T0 + HIVE_LIFETIME + 50, copy=unbegun.operations)
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(rows, reads))
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    after = _state(unbegun)
    status = _bundle(after, unbegun)
    assert status["tx_id"] == SIGNED_TX                    # signed 10 s after the claim, far below the latest page
    assert status["state"] == "outcome_unknown"
    _held(after, unbegun)
    paged = [start for start in reads if start >= 0]
    assert paged and min(paged) > 150                      # bounded: it stopped near the run's creation, not at index 0


def test_no_own_operation_after_expiry_keeps_the_claim_and_reads_again_after_15_minutes(unbegun, monkeypatch):
    reads = []
    rows = _deep_rows(T0 + HIVE_LIFETIME - 100)            # the node shows nothing newer than the expiry bound
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(rows, reads))
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    _held(_state(unbegun), unbegun)
    count = len(reads)
    assert count
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60 + OPEN_RETRY - 5)
    _held(_state(unbegun), unbegun)
    assert len(reads) == count                             # no read before 15 minutes
    rows.append(_other(len(rows), T0 + HIVE_LIFETIME + 500))   # a newer own action of his
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60 + OPEN_RETRY + 5)
    _released(_state(unbegun), unbegun)


def test_a_failed_history_read_keeps_the_claim_held(unbegun, monkeypatch):
    def broken(account, start):
        raise OSError("node down")
    monkeypatch.setattr(harvest_routing_bridge, "_history", broken)
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    _held(_state(unbegun), unbegun)


def test_starting_routing_frees_held_durable_claims_without_taking_a_live_slot(unbegun, monkeypatch):
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(_deep_rows(T0 + HIVE_LIFETIME + 50)))
    monkeypatch.setattr(runs, "_RUNS", {})                                     # a server restart: only the durable file
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    request = types.SimpleNamespace(app=unbegun.client.app)
    released = runs.release_account_unbegun(unbegun.root, PLAYER, routes_routing_v2._held_lookup(request, PLAYER),
                                            routes_routing_v2._held_fence(request, PLAYER))
    assert released == 1
    assert runs._RUNS == {}
    durable = json.loads((unbegun.root / "routing_claims_r6" / PLAYER / f"{unbegun.run_id}.json").read_text())
    assert durable["bundles"][unbegun.bundle_id]["state"] == "stopped"


# Begun, no id, Stop (round 3, M1)

def test_begun_claim_after_stop_is_held_until_safe_and_freed_only_when_history_proves_absence(begun, monkeypatch):
    # IN-1284 bound: the attempt signed the server-verified envelope (expires T0 + 600), so it is that expiry + 2 min
    # not 65 minutes. Written out here: T0 + 720.
    until = T0 + 720
    reads = []
    rows = _deep_rows(until - 30, upto=until - 30)         # nothing of his after the bound yet
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(rows, reads))
    _at(monkeypatch, until - 1)
    _held(_state(begun), begun)
    assert reads == []                                     # still inside the attempt's lifetime: nothing read
    _at(monkeypatch, until + 5)
    _held(_state(begun), begun)                            # read, but no newer own action: proves nothing
    assert reads
    count = len(reads)
    _at(monkeypatch, until + 5 + OPEN_RETRY - 5)
    _held(_state(begun), begun)
    assert len(reads) == count
    rows.append(_other(len(rows), until + 200))
    _at(monkeypatch, until + 5 + OPEN_RETRY + 5)
    after = _state(begun)
    _released(after, begun)
    assert after["state"] == "stopped"


def test_begun_claim_with_a_signed_copy_is_attached_and_then_checked_by_the_server(begun, monkeypatch):
    calls = []
    rows = _deep_rows(T0 + 4000, copy=begun.operations)
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(rows))
    monkeypatch.setattr(runs.chain_verify, "get_transaction",
                        lambda tx: calls.append(("chain", tx)) or ({"operations": begun.operations}, None))
    # Land 1.99: ordinary swaps charge 5% (announcement; maintainer
    # work/notes/-full-199/report.md). 10 Grain in a 1000/1000 pool
    # returns 9.411 DEC; the former 9 DEC is below the protected minimum.
    payload = json.loads(begun.operations[0][1]["json"])
    reply = {"trx_info": {"id": SIGNED_TX, "player": PLAYER, "type": "land_operation", "data": json.dumps(payload),
                          "success": True, "result": {"success": True, "result": {"success": True,
                                                                                    "data": {"dec_amount": "9.411"}}}}}

    class Transport:
        def __init__(self, **_):
            pass

        def get_json(self, url):
            calls.append(("game", url))
            return types.SimpleNamespace(data=reply)
    monkeypatch.setattr(runs, "FixedGetTransport", Transport)
    _at(monkeypatch, T0 + 721)
    attached = _state(begun)
    assert _bundle(attached, begun)["tx_id"] == SIGNED_TX
    _held(attached, begun, ("attached", "checking"))        # never released: amounts stay held while it is checked
    assert calls == [("chain", SIGNED_TX)]                 # M4: the server starts the normal chain check itself
    _at(monkeypatch, T0 + 721 + 30)
    _state(begun)
    assert len(calls) == 1                                 # paced: one read per minute
    _at(monkeypatch, T0 + 721 + 61)
    done = _state(begun)
    assert [kind for kind, _ in calls] == ["chain", "game"]
    assert _bundle(done, begun)["state"] == "confirmed"
    assert {item["state"] for item in done["reservations"].values()} == {"consumed"}


def test_begun_claim_after_stop_also_frees_on_the_browsers_existing_expiry_proof(begun, monkeypatch):
    """Reuse (M1): when the page's confirmer already got the server's own expiry proof for the attempt
    (/api/confirm/find, ledger_routing_release), the Stopped claim is freed by replay_release, no new read needed."""
    request = types.SimpleNamespace(app=begun.client.app)

    def proven(row):
        record = row["attempts"][ATTEMPT]
        record.update(begin_confirmed=True, verified_envelope_expiry=T0 + 600, closed_at=T0 + 20,
                      expiry={"status": "absent", "covered": True, "at": T0 + 3920})
    routes_confirm.ledger_update(request, PLAYER, begun.operations, proven, create=False, attempt=ATTEMPT)
    monkeypatch.setattr(harvest_routing_bridge, "_history", lambda a, s: pytest.fail("no new own-history read"))
    _at(monkeypatch, T0 + 721)                             # due for both; the existing proof frees it first, no read
    _released(_state(begun), begun)


def test_a_begun_attempt_with_no_fixed_expiry_and_an_open_wallet_request_stays_held(tmp_path, monkeypatch):
    case = _claimed(tmp_path, monkeypatch)
    begin = case.client.post(f"/api/confirm/intent?player={PLAYER}",
                             json={"operations": case.operations, "attempt": ATTEMPT, "event": "begin", "staged": "none"})
    assert begin.status_code == 200, begin.text
    _stop(case)
    monkeypatch.setattr(harvest_routing_bridge, "_history", lambda a, s: pytest.fail("no own-history read"))
    _at(monkeypatch, T0 + 10 * HIVE_LIFETIME)
    _held(_state(case), case)                              # a still-open request could sign later: never freed blindly


# Races and robustness (round 3, L1-L3)

def test_a_begin_recorded_during_the_scan_prevents_the_release(unbegun, monkeypatch):
    request = types.SimpleNamespace(app=unbegun.client.app)
    landed = []

    def begin_mid_scan(start):
        if landed:
            return
        landed.append(start)
        now = time.time()
        routes_confirm.ledger_update(request, PLAYER, unbegun.operations,
                                     lambda row: routes_confirm._apply_event(row, {"operations": unbegun.operations},
                                                                             now, "begin", ATTEMPT),
                                     register_attempt=ATTEMPT, attempt=ATTEMPT)
    rows = _deep_rows(T0 + HIVE_LIFETIME + 50)
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(rows, hook=begin_mid_scan))
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    after = _state(unbegun)
    assert landed                                          # the begin really landed while the history was being read
    _held(after, unbegun)


def test_the_account_lock_is_free_while_hive_is_read(unbegun, monkeypatch):
    free = []

    def probe(start):
        def other():
            with runs.locked(unbegun.root, PLAYER):
                free.append(start)
        thread = threading.Thread(target=other)
        thread.start()
        thread.join(2)
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(_deep_rows(T0 + HIVE_LIFETIME + 50), hook=probe))
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    _released(_state(unbegun), unbegun)
    assert free                                            # another call of this account got the lock mid-read


def test_an_attach_refusal_inside_the_release_keeps_the_claim_held_and_reads_working(unbegun, monkeypatch, caplog):
    monkeypatch.setattr(harvest_routing_bridge, "_history",
                        _history_of(_deep_rows(T0 + HIVE_LIFETIME + 50, copy=unbegun.operations)))

    def refuse(*args, **kwargs):
        raise routing.RoutingError("This transaction is already bound to another bundle")
    monkeypatch.setattr(runs, "attach", refuse)
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    with caplog.at_level(logging.WARNING, logger="ceres.routing"):
        first = _state(unbegun)
    _held(first, unbegun)
    assert not _bundle(first, unbegun).get("tx_id")
    assert "held_attach_refused" in caplog.text
    _at(monkeypatch, T0 + HIVE_LIFETIME + 61)
    _held(_state(unbegun), unbegun)                        # the next read of the run still works


def _bind_envelope(case, monkeypatch):
    monkeypatch.setattr(runs.chain_verify, "_http_rpc_call", lambda node, method, params: {
        "head_block_number": 12_345_678, "head_block_id": BLOCK_ID, "time": _stamp(T0)})
    _post(case, "head")
    transaction = {"ref_block_num": 12_345_678 & 65535,
                   "ref_block_prefix": int.from_bytes(bytes.fromhex(BLOCK_ID[8:16]), "little"),
                   "expiration": _stamp(T0 + 600), "operations": case.operations, "extensions": []}
    assert _bundle(_post(case, "envelope", {"transaction": transaction}), case)["verified_envelope_expiry"] == T0 + 600


def test_an_unbegun_claim_with_a_checked_envelope_is_held_until_its_expiry_plus_two_minutes(tmp_path, monkeypatch):
    """Aletheia F3 #2 / IN-1284: the envelope bound on its own. Envelope expires T0 + 600, so the bound is T0 + 720,
    not 65 minutes; a refused begin, then Stop."""
    case = _claimed(tmp_path, monkeypatch)
    _bind_envelope(case, monkeypatch)
    refused = case.client.post(f"/api/confirm/intent?player={PLAYER}",
                               json={"operations": case.operations, "attempt": "not-an-attempt", "event": "begin", "staged": "none"})
    assert refused.status_code == 422
    _stop(case)
    reads = []
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(_deep_rows(T0 + 800), reads))
    _at(monkeypatch, T0 + 719)
    _held(_state(case), case)
    assert reads == []                                     # before T0 + 720 nothing is read
    _at(monkeypatch, T0 + 725)
    _released(_state(case), case)                          # a newer own action (T0 + 800) and no copy: freed
    assert reads


def test_a_released_routing_claim_can_never_begin_a_wallet_signing(unbegun, monkeypatch):
    """Aletheia F3 #1: a page with a stale parked review (or any stale state) cannot sign a claim the server freed:
    /api/confirm/intent refuses the begin, so the wallet is never opened, and no attempt is recorded."""
    request = types.SimpleNamespace(app=unbegun.client.app)
    begin = {"operations": unbegun.operations, "attempt": ATTEMPT, "event": "begin", "staged": "none"}
    stopped = unbegun.client.post(f"/api/confirm/intent?player={PLAYER}", json=begin)
    assert stopped.status_code == 409                      # stopped: no longer held for signing
    monkeypatch.setattr(harvest_routing_bridge, "_history", _history_of(_deep_rows(T0 + HIVE_LIFETIME + 50)))
    _at(monkeypatch, T0 + HIVE_LIFETIME + 60)
    _released(_state(unbegun), unbegun)
    after = unbegun.client.post(f"/api/confirm/intent?player={PLAYER}", json=begin)
    assert after.status_code == 409, after.text
    assert "no longer held for signing" in after.json()["detail"]
    assert not routes_confirm.ledger_has_attempt(request, PLAYER, unbegun.operations)


def test_a_held_claim_still_begins_normally(tmp_path, monkeypatch):
    case = _claimed(tmp_path, monkeypatch)
    ok = case.client.post(f"/api/confirm/intent?player={PLAYER}",
                          json={"operations": case.operations, "attempt": ATTEMPT, "event": "begin", "staged": "none"})
    assert ok.status_code == 200, ok.text
