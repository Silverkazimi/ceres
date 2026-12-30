"""IN-1264 round 5 (guard-design.md T1, T2, T3, T6): the routing begin guard reads no live-run memory into `_RUNS`
(I4), never waits on the routing account lock (I5), and keeps the release fence order (I2).

Real: the run service, claims, durable claim files, /api/confirm/intent and /api/confirm/find, the ledger and its release
fence, the server sweep. Replaced: Hive (own history, the head), the chain read (a fake that blocks on an Event) and the
clock. The clock seam is `time.time`, frozen for the whole test; the per-client rate limiter (time.monotonic) is
switched off so no unfrozen clock is used. Elapsed time is measured with time.perf_counter, which the code never reads."""
import copy
import json
import threading
import time
import types
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import harvest_routing as routing
from ceres import harvest_routing_bridge, routes_confirm, routes_routing_v2, routing_plan, routing_runs_v2 as runs

PLAYER = "fixtureowner"
T0 = 1_900_000_000.0
HIVE_LIFETIME = 3900
BEGIN_BOUND_S = 2.5                 # shared-confirmer.js BEGIN_BOUND_MS, written out
ATTEMPT = "0123456789abcdef0123"
OTHER_ATTEMPT = "fedcba9876543210fedc"
REFUSED = "no longer held for signing"
OTHER_TX = "1" * 40
NONCE_TEXT = ("Another signing of this approval is already open. Ceres keeps the amounts held until that signing "
              "is settled.")
_LATE = []                          # threads of _timed calls that outlived their bound; joined before the next test


@pytest.fixture(autouse=True)
def frozen(monkeypatch, tmp_path):
    monkeypatch.setenv("CERES_CLIENT_LIMITS", "off")
    monkeypatch.setattr(runs, "_RUNS", {})
    clock = types.SimpleNamespace(now=T0)
    monkeypatch.setattr(time, "time", lambda: clock.now)
    root = tmp_path / "data"
    root.mkdir()
    yield types.SimpleNamespace(clock=clock, root=root)
    while _LATE:                    # a begin that waited (old code) must not write into the next test's `_RUNS`
        _LATE.pop().join(60)


def _app(root):
    app = FastAPI()
    app.include_router(routes_confirm.router)
    app.include_router(routes_routing_v2.router)
    app.state.ceres_config = types.SimpleNamespace(player=None, root=str(root), routing_kinds={"sale_dec"},
                                                   routing_offer_kinds=set(), harvest_routing_signing_enabled=True)
    return TestClient(app)


def _preview(quantity, preview_id):
    """One server-shaped Posting sale preview; a different quantity gives different operations and nonces."""
    pool = routing.Pool(1, "GRAIN", routing.amount("1000"), routing.amount("1000"), routing.amount("1000"), False)
    rule = {"id": "sale-1", "kind": "sell", "source_region": "PR-AAA-1", "symbol": "GRAIN",
            "destination_symbol": "DEC", "quantity": quantity, "slippage": "2.5"}
    quote = routing.swap_quote("GRAIN", "DEC", quantity, {"GRAIN": pool}, "2.5")
    step = {"id": "sale-1", "kind": "sell", "status": "ready", "source_region": "PR-AAA-1",
            "destination_region": routing.INVENTORY, "symbol": "GRAIN", "destination_symbol": "DEC",
            "quantity": quantity, "slippage": "2.5", "quote": quote.public()}
    manifest = routing_plan.compile_manifest(rules=[rule], steps=[step], pools={"GRAIN": pool},
                                             account=PLAYER, regions=1, enabled_kinds={"sale_dec"})
    return {"player": PLAYER, "phase": "after", "blocked": False, "manifest": manifest, "preview_id": preview_id,
            "preview_digest": "offline-digest", "rules": [rule], "steps": [step],
            "state": {"pools": [{"id": 1, "symbol": "GRAIN", "resource_quantity": "1000", "dec_quantity": "1000",
                                 "total_shares": "1000", "external": False}]}}


def _claim(root, quantity):
    with runs.locked(root, PLAYER) as folder:
        record = runs.create(folder, PLAYER, _preview(str(quantity), f"preview-{quantity}"), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        operations = runs.claim(folder, record, bundle_id, {"sale_dec"}, True)["operations"]
    return types.SimpleNamespace(run_id=record["run_id"], token=record["run_token"], bundle_id=bundle_id,
                                 operations=operations)


def _begin(client, operations, attempt=ATTEMPT):
    return client.post(f"/api/confirm/intent?player={PLAYER}",
                       json={"operations": operations, "attempt": attempt, "event": "begin", "staged": "none"})


def _timed(call, bound=BEGIN_BOUND_S):
    """Run `call` in its own thread; return (result, seconds), or (None, None) if it did not finish within the bound."""
    out = {}

    def target():
        started = time.perf_counter()
        out["result"] = call()
        out["elapsed"] = time.perf_counter() - started
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(bound)
    if thread.is_alive():
        _LATE.append(thread)
    return (out.get("result"), out.get("elapsed")) if "elapsed" in out else (None, None)


def _stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _newer_history(newest):
    """His own history with one action after the bound and no copy of any routing operation."""
    rows = [[0, {"trx_id": OTHER_TX, "timestamp": _stamp(newest),
                 "op": ["custom_json", {"id": "sm_battle", "json": "{}", "required_auths": [],
                                        "required_posting_auths": [PLAYER]}]}]]
    return lambda account, start: [list(row) for row in rows]


def _released_claim(env, client, monkeypatch, quantity=12):
    """A claim whose begin was refused (nothing recorded), Stopped, then freed by the server's own proof (sweep)."""
    case = _claim(env.root, quantity)
    assert client.post(f"/api/confirm/intent?player={PLAYER}",
                       json={"operations": case.operations, "attempt": "not-an-attempt", "event": "begin", "staged": "none"}).status_code == 422
    with runs.locked(env.root, PLAYER) as folder:
        runs.stop(folder, runs.read(folder, PLAYER, case.run_id))
    env.clock.now = T0 + HIVE_LIFETIME + 60
    monkeypatch.setattr(harvest_routing_bridge, "_history", _newer_history(env.clock.now - 10))
    request = types.SimpleNamespace(app=client.app)
    released = runs.release_account_unbegun(env.root, PLAYER, routes_routing_v2._held_lookup(request, PLAYER),
                                            routes_routing_v2._held_fence(request, PLAYER))
    assert released == 1
    stored = json.loads((env.root / "routing_claims_r6" / PLAYER / f"{case.run_id}.json").read_text())
    assert stored["bundles"][case.bundle_id]["state"] == "stopped"
    return case


# T1 (Aletheia F4 #1): a begin and a find never add durable runs to `_RUNS`

def _five_durable_after_restart(env):
    for quantity in range(10, 15):
        _claim(env.root, quantity)
    assert len(list((env.root / "routing_claims_r6" / PLAYER).glob("*.json"))) == 5
    runs._RUNS.clear()                                     # a server restart: only the durable files remain


def _next_run_can_start(env):
    with runs.locked(env.root, PLAYER) as folder:
        record = runs.create(folder, PLAYER, _preview("20", "preview-next"), {"sale_dec"})
    assert record["state"] == "ready"


def test_t1_a_begin_after_restart_never_fills_the_live_run_slots(frozen):
    _five_durable_after_restart(frozen)
    client = _app(frozen.root)
    other = _preview("99", "never-claimed")["manifest"]["bundles"][0]["operations"]
    operations = [["custom_json", {"id": "sm_land_operation", "required_auths": [], "required_posting_auths": [PLAYER],
                                   "json": json.dumps({"op": "harvest_all", "n": "ab" * 12, "regions": len(other)})}]]
    assert _begin(client, operations).status_code == 200
    assert runs._RUNS == {}
    _next_run_can_start(frozen)


def test_t1_a_find_after_restart_never_fills_the_live_run_slots(frozen, monkeypatch):
    _five_durable_after_restart(frozen)
    client = _app(frozen.root)

    def no_node(*args, **kwargs):
        raise OSError("no Hive in this test")
    monkeypatch.setattr(harvest_routing_bridge, "_history", no_node)
    monkeypatch.setattr(routes_confirm, "_hive_rpc", no_node)
    operations = [["custom_json", {"id": "sm_land_operation", "required_auths": [], "required_posting_auths": [PLAYER],
                                   "json": json.dumps({"op": "harvest_all", "n": "cd" * 12})}]]
    client.post(f"/api/confirm/find?player={PLAYER}", json={"operations": operations, "attempt": ATTEMPT})
    assert runs._RUNS == {}
    _next_run_can_start(frozen)


# T2 (Aletheia F4 #2): a begin never waits on the account lock a reconcile holds across a chain read

def test_t2_begins_answer_at_once_while_a_reconcile_holds_the_account_lock_over_a_chain_read(frozen, monkeypatch):
    client = _app(frozen.root)
    released = _released_claim(frozen, client, monkeypatch)          # freed by the server: its begin must be refused
    attached = _claim(frozen.root, 10)
    with runs.locked(frozen.root, PLAYER) as folder:
        runs.attach(folder, runs.read(folder, PLAYER, attached.run_id), attached.bundle_id, "a" * 40)
    held = _claim(frozen.root, 11)                                    # a held claim of the same account
    entered, unblock = threading.Event(), threading.Event()

    def blocked_chain(tx_id):
        entered.set()
        unblock.wait(30)
        return None, "not_found"

    def reconcile():
        with runs.locked(frozen.root, PLAYER) as folder:
            record = runs.read(folder, PLAYER, attached.run_id)
            runs.reconcile(folder, record, attached.bundle_id, "chain", chain_get=blocked_chain)
    thread = threading.Thread(target=reconcile, daemon=True)
    thread.start()
    try:
        assert entered.wait(5)                                        # the reconcile is inside its chain read, locked
        ok, ok_s = _timed(lambda: _begin(client, held.operations))
        refused, refused_s = _timed(lambda: _begin(client, released.operations, OTHER_ATTEMPT))
    finally:
        unblock.set()
        thread.join(10)
    assert ok is not None and ok_s < BEGIN_BOUND_S, "a begin waited on the account lock"
    assert ok.status_code == 200, ok.text
    assert refused is not None and refused_s < BEGIN_BOUND_S, "a refused begin waited on the account lock"
    assert refused.status_code == 409 and REFUSED in refused.json()["detail"]


# T3 (I2): the release fence and the begin, in both orders, and a second attempt

def test_t3_a_claim_released_first_refuses_the_begin_without_loading_it(frozen, monkeypatch):
    client = _app(frozen.root)
    released = _released_claim(frozen, client, monkeypatch)
    runs._RUNS.clear()                                                # restart: the released claim is on disk only
    refused = _begin(client, released.operations)
    assert refused.status_code == 409 and REFUSED in refused.json()["detail"]
    assert not routes_confirm.ledger_has_attempt(types.SimpleNamespace(app=client.app), PLAYER, released.operations)
    assert runs._RUNS == {}


def test_t3_a_begin_between_proof_and_fence_lands_and_the_release_is_refused(frozen, monkeypatch):
    client = _app(frozen.root)
    case = _claim(frozen.root, 10)                                    # held, never begun: due for release at T0 + 3900
    frozen.clock.now = T0 + HIVE_LIFETIME + 60
    monkeypatch.setattr(harvest_routing_bridge, "_history", _newer_history(frozen.clock.now - 10))
    request = types.SimpleNamespace(app=client.app)
    real_fence = routes_routing_v2._held_fence(request, PLAYER)
    injected = {}

    def fence(operations, fingerprint, envelope):
        # The proof is made; apply_held holds the account lock and is about to commit. A begin arrives now.
        injected["begin"] = _timed(lambda: _begin(client, case.operations))
        return real_fence(operations, fingerprint, envelope)
    released = runs.release_account_unbegun(frozen.root, PLAYER, routes_routing_v2._held_lookup(request, PLAYER), fence)
    begin, seconds = injected["begin"]
    assert begin is not None and seconds < BEGIN_BOUND_S, "the begin waited on the releasing account lock"
    assert begin.status_code == 200, begin.text                       # still held: the begin is recorded
    assert released == 0                                              # the fence saw the new attempt: not released
    with runs.locked(frozen.root, PLAYER) as folder:
        status = runs.read(folder, PLAYER, case.run_id)["bundles"][case.bundle_id]
    assert status["state"] == "claimed" and not status.get("tx_id")


def test_t3_a_second_attempt_for_the_same_operations_is_refused_at_once(frozen):
    client = _app(frozen.root)
    case = _claim(frozen.root, 10)
    first = _begin(client, case.operations, ATTEMPT)
    assert first.status_code == 200, first.text
    holding, done = threading.Event(), threading.Event()

    def hold():
        with runs.locked(frozen.root, PLAYER):
            holding.set()
            done.wait(30)
    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    try:
        assert holding.wait(5)
        second, seconds = _timed(lambda: _begin(client, case.operations, OTHER_ATTEMPT))
    finally:
        done.set()
        thread.join(10)
    assert second is not None and seconds < BEGIN_BOUND_S, "the second begin waited on the account lock"
    assert second.status_code == 409
    assert second.json()["detail"] == NONCE_TEXT       # round 6: plain words, true whatever the other attempt does
    assert "nonce" not in second.json()["detail"].lower()


# T6: many large durable claim files

def test_t6_a_begin_with_300_large_durable_claim_files_answers_in_time(frozen, monkeypatch):
    client = _app(frozen.root)
    template = _claim(frozen.root, 10)
    directory = frozen.root / "routing_claims_r6" / PLAYER
    record = json.loads((directory / f"{template.run_id}.json").read_text())
    shape = next(iter(record["operations"].values()))
    for index in range(1000):                                         # a long run: many settled operations
        record["operations"][f"op-pad-{index:04d}"] = copy.deepcopy(shape)
    for index in range(300):
        clone = dict(record, run_id=f"{index:032x}")
        (directory / f"{index:032x}.json").write_text(json.dumps(clone, separators=(",", ":")))
    runs._RUNS.clear()
    held = _claim(frozen.root, 11)
    assert len(list(directory.glob("*.json"))) == 302
    assert (directory / f"{0:032x}.json").stat().st_size > 50_000
    ok, seconds = _timed(lambda: _begin(client, held.operations), bound=30)
    assert ok is not None and ok.status_code == 200, getattr(ok, "text", None)
    assert seconds < BEGIN_BOUND_S, f"begin took {seconds:.2f} s"
    assert set(runs._RUNS) == {(PLAYER, held.run_id)}


# Round 6 (aletheia-fix5 2, 3): check 2 of the begin, and the find's replay forgetting what it read in

def test_r6_a_release_committed_between_the_two_checks_refuses_the_begin_and_gives_no_token(frozen, monkeypatch):
    """Check 1 sees a held claim; a release then commits (a fenced one: the claim file says stopped); check 2, after the
    attempt is recorded, must refuse with 409 and no token. Without check 2 this begin would answer 200."""
    client = _app(frozen.root)
    case = _claim(frozen.root, 10)
    real = runs.begin_refusal
    calls = []

    def hooked(root, player, operations):
        calls.append(1)
        answer = real(root, player, operations)
        if len(calls) == 1:
            assert answer is None                                        # check 1: still held
            with runs.locked(frozen.root, PLAYER) as folder:             # the fenced release commits now
                runs.stop(folder, runs.read(folder, PLAYER, case.run_id))
        return answer
    monkeypatch.setattr(runs, "begin_refusal", hooked)
    response = _begin(client, case.operations)
    assert len(calls) == 2, "the begin must check twice"
    assert response.status_code == 409, response.text
    assert "no longer held for signing" in response.json()["detail"]
    assert "token" not in response.text and "begin_token" not in response.json()


def test_r6_a_find_that_replays_five_durable_claims_leaves_the_live_run_slots_free(frozen, monkeypatch):
    """The find reaches replay_account_claims (own history proves the begun attempt absent); the 5 durable runs it reads
    in are forgotten, so the next run can still be created. Without `_forget` the replay fills the 5 slots."""
    client = _app(frozen.root)
    cases = [_claim(frozen.root, quantity) for quantity in range(10, 15)]
    case = cases[0]
    assert _begin(client, case.operations).status_code == 200
    runs._RUNS.clear()                                                   # restart: only the durable files remain

    def closed(row):                                                     # the page's begin token came back, wallet closed
        row["attempts"][ATTEMPT].update(begin_confirmed=True, closed_at=T0 + 20)
    routes_confirm.ledger_update(types.SimpleNamespace(app=client.app), PLAYER, case.operations, closed,
                                 create=False, attempt=ATTEMPT)
    frozen.clock.now = T0 + HIVE_LIFETIME + 60
    monkeypatch.setattr(harvest_routing_bridge, "_history", _newer_history(frozen.clock.now - 10))
    replays = []
    real = runs.replay_account_claims

    def spy(root, player, lookup):
        replays.append(1)
        return real(root, player, lookup)
    monkeypatch.setattr(runs, "replay_account_claims", spy)
    monkeypatch.setattr(routes_confirm, "prove_own_action", lambda *a, **k: {"status": "absent", "covered": True})
    response = client.post(f"/api/confirm/find?player={PLAYER}", json={"operations": case.operations, "attempt": ATTEMPT})
    assert response.status_code == 200, response.text
    assert replays == [1], (response.json(), "the find did not reach replay_account_claims")
    assert runs._RUNS == {}
    _next_run_can_start(frozen)
