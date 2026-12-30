"""Bounded checks of the round-6 durable nonce registration seam."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from ceres import routes_confirm as confirm
from ceres.routes_confirm import ledger_update


def _request(root):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=SimpleNamespace(root=root))))


def _ops(nonce):
    return [["custom_json", {"id": "sm_land_operation", "json": {"n": nonce},
                             "required_posting_auths": ["alice"], "required_auths": []}]]


def test_reused_signed_nonce_is_rejected_after_restart(tmp_path):
    first = _request(tmp_path)
    ops = _ops("abcdefghij")
    assert ledger_update(first, "alice", ops, lambda row: True, register_attempt="a" * 16)
    # Replaying the exact begin for the same attempt is safe.
    assert ledger_update(_request(tmp_path), "alice", ops, lambda row: True, register_attempt="a" * 16)
    with pytest.raises(HTTPException) as conflict:
        ledger_update(_request(tmp_path), "alice", ops, lambda row: True, register_attempt="b" * 16)
    assert conflict.value.status_code == 409
    # A distinct account can use the same nonce; a new nonce can be registered here.
    assert ledger_update(_request(tmp_path), "bob", ops, lambda row: True, register_attempt="b" * 16)
    assert ledger_update(_request(tmp_path), "alice", _ops("klmnopqrst"), lambda row: True, register_attempt="b" * 16)


def test_action_id_survives_revision_and_repeat_is_distinct(tmp_path):
    request = _request(tmp_path)
    first = _ops("abcdefghij")
    changed = _ops("klmnopqrst")
    a = "a" * 16
    b = "b" * 16
    c = "c" * 16
    def begin(ops, attempt, action_id=None):
        return ledger_update(request, "alice", ops,
                             lambda row: confirm._apply_event(row, {"operations": ops}, 100, "begin", attempt),
                             register_attempt=attempt, attempt=attempt, action_id=action_id)
    first_result = begin(first, a)
    assert first_result["revision"] == 1
    revised = begin(changed, b, first_result["action_id"])
    assert revised["action_id"] == first_result["action_id"]
    assert revised["revision"] == 2
    repeated = begin(_ops("mnopqrstuv"), c)
    assert repeated["action_id"] != first_result["action_id"]


def test_semantic_candidate_respects_first_begin_and_retains_provenance(tmp_path):
    request = _request(tmp_path)
    first = _ops("abcdefghij")
    changed_nonce = _ops("klmnopqrst")
    a = "a" * 16
    identity = ledger_update(request, "alice", first,
                             lambda row: confirm._apply_event(row, {"operations": first}, 200, "begin", a),
                             register_attempt=a, attempt=a)["action_id"]
    def row(index, timestamp, nonce, tx):
        from datetime import datetime, timezone
        return [index, {"timestamp": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
                        "trx_id": tx, "op": _ops(nonce)[0]}]
    too_early = "1" * 40
    at_boundary = "2" * 40
    candidates = confirm.retain_candidates(request, "alice", first, a,
        [row(1, 79, "klmnopqrst", too_early), row(2, 80, "klmnopqrst", at_boundary)], action_id=identity)
    by_id = {item["tx_id"]: item for item in candidates["matches"]}
    assert not by_id[too_early]["eligible"]
    assert by_id[at_boundary]["eligible"]
    assert by_id[at_boundary]["semantic"] == [1]
    assert by_id[at_boundary]["exact"] == []
    assert by_id[at_boundary]["indexes"] == [2]
    assert candidates["found"] == at_boundary
    assert confirm.ledger_absence(request, "alice", a, first)["status"] == "found"
    assert confirm.ledger_attempt(request, "alice", a)["action_match"] is True


def test_overflow_is_immediate_and_survives_reload(tmp_path):
    request = _request(tmp_path)
    for i in range(18):
        nonce = f"{i:010d}"
        ops = _ops(nonce)
        attempt = f"{i:016x}"
        result = ledger_update(request, "alice", ops,
                               lambda row, ops=ops, attempt=attempt:
                                   confirm._apply_event(row, {"operations": ops}, 100 + i, "begin", attempt),
                               register_attempt=attempt, attempt=attempt)
        assert result["read_mode"] == "fast"
    ops = _ops("overflow01")
    result = ledger_update(_request(tmp_path), "alice", ops,
                           lambda row: confirm._apply_event(row, {"operations": ops}, 119, "begin", "f" * 16),
                           register_attempt="f" * 16, attempt="f" * 16)
    assert result["overflow"] is True
    assert result["status_line"] == "Many actions at once: checking every 15 seconds"


def test_stale_expiry_worker_cannot_publish_or_claim_absence():
    row = {"attempts": {"a": {"gen": 2, "expiry": {"run": "fresh"},
                              "closed_at": 1, "begin_at": 0, "begin_confirmed": True}}}
    stale = confirm.expiry_settle({"status": "found", "tx_id": "1" * 40}, "a", "old", 1)
    assert stale(row) is False
    assert "found" not in row
    row["matches"] = {"2" * 40: {"eligible": True, "excluded_final_owner": False}}
    current = confirm.expiry_settle({"status": "absent"}, "a", "fresh", 2)
    assert current(row) is False
    assert row["attempts"]["a"]["expiry"]["run"] == "fresh"


def test_every_candidate_keeps_its_own_game_verdict(tmp_path):
    request = _request(tmp_path)
    ops = _ops("abcdefghij")
    attempt = "a" * 16
    action_id = ledger_update(request, "alice", ops,
                              lambda row: confirm._apply_event(row, {"operations": ops}, 200, "begin", attempt),
                              register_attempt=attempt, attempt=attempt)["action_id"]
    from datetime import datetime, timezone
    rows = [[index, {"timestamp": datetime.fromtimestamp(200 + index, timezone.utc).isoformat(),
                     "trx_id": f"{index:040x}", "op": _ops(nonce)[0]}]
            for index, nonce in ((1, "abcdefghij"), (2, "klmnopqrst"))]
    confirm.retain_candidates(request, "alice", ops, attempt, rows, action_id=action_id)
    confirm.retain_game_verdict(request, "alice", ops, f"{1:040x}", [{"state": "confirmed"}])
    confirm.retain_game_verdict(request, "alice", ops, f"{2:040x}", [{"state": "refused"}])
    result = confirm.retain_candidates(_request(tmp_path), "alice", ops, attempt, rows, action_id=action_id)
    assert {item["tx_id"]: item["verdicts"][0]["state"] for item in result["matches"]} == {
        f"{1:040x}": "confirmed", f"{2:040x}": "refused"}


def _budget():
    return {"fast_calls": [], "tail_calls": [], "coverage_calls": [], "fast_remaining": {},
            "inflight": {}, "tail_last": None, "coverage_queue": [], "coverage_active": None}


def test_four_fast_windows_keep_independent_due_offsets_with_three_in_flight():
    budget = _budget()
    rows = []
    for index, begin in enumerate((0, .1, .2, .3)):
        action_id = f"{index:032x}"
        attempt = f"{index:016x}"
        row = {"action_id": action_id, "attempts": {attempt: {"first_at": begin,
                 "fast_anchor": begin, "fast_index": 0, "read_mode": "fast"}}}
        budget["fast_remaining"][f"{action_id}:{attempt}"] = 20
        rows.append((row, attempt, begin))
    first = [confirm._account_read_plan(row, budget, attempt, begin) for row, attempt, begin in rows]
    assert [item.get("read") for item in first] == ["fast", "fast", "fast", None]
    assert first[3]["wait"] == 1
    assert len(budget["inflight"]) == 3
    budget["inflight"].pop(first[0]["token"])
    fourth = confirm._account_read_plan(rows[3][0], budget, rows[3][1], 16)
    assert fourth["read"] == "fast"
    assert len(budget["inflight"]) == 3
    assert [row["attempts"][attempt]["fast_index"] for row, attempt, _ in rows] == [1, 1, 1, 5]


def test_one_tail_reader_serves_fifty_epochs_and_rolls_at_hour_boundary():
    budget = _budget()
    rows = [( {"action_id": f"{index:032x}", "attempts": {f"{index:016x}": {
                 "first_at": 0, "read_mode": "overflow"}}}, f"{index:016x}")
            for index in range(50)]
    for tick in range(0, 3600, 15):
        for row, attempt in rows:
            plan = confirm._account_read_plan(row, budget, attempt, tick)
            if "token" in plan:
                budget["inflight"].pop(plan["token"])
        assert len(budget["tail_calls"]) <= 240
    assert len(budget["tail_calls"]) == 240
    assert "wait" in confirm._account_read_plan(rows[0][0], budget, rows[0][1], 3599)
    next_hour = confirm._account_read_plan(rows[0][0], budget, rows[0][1], 3600)
    assert next_hour["read"] == "tail"
    assert len(budget["tail_calls"]) == 240


def test_coverage_quantum_requeues_fifo_after_failure():
    budget = _budget()
    a = {"action_id": "a" * 32, "attempts": {"a": {}}}
    b = {"action_id": "b" * 32, "attempts": {"b": {}}}
    first = confirm._coverage_plan(a, budget, "a", 0)
    assert "run" in first
    assert confirm._coverage_plan(b, budget, "b", 0)["reason"] == "coverage-queue"
    assert confirm._coverage_release(budget, first["run"], requeue=True)
    second = confirm._coverage_plan(b, budget, "b", 1)
    assert "run" in second
    assert budget["coverage_queue"] == ["b" * 32 + ":b", "a" * 32 + ":a"]


def test_claimed_routing_run_replays_after_process_memory_loss(tmp_path):
    from ceres import routing_runs_v2 as runs
    from tests.ceres.test_routing_v2_service import _preview
    player = "fixtureowner"
    with runs.locked(tmp_path, player) as folder:
        record = runs.create(folder, player, _preview(player), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        runs.claim(folder, record, bundle_id, {"sale_dec"}, True)
        run_id = record["run_id"]
        runs._RUNS.pop((player, run_id))
        restored = runs.read(folder, player, run_id)
        assert restored["bundles"][bundle_id]["state"] == "claimed"
        assert restored["bundles"][bundle_id]["claim"]["operations"]
    runs.purge_all(tmp_path)
    with runs.locked(tmp_path, player) as folder:
        replayed = runs.read(folder, player, run_id)
        assert replayed["bundles"][bundle_id]["state"] == "claimed"


def test_a_transaction_another_action_signed_is_never_offered_to_its_repeat(tmp_path):
    """Since 1.16.2 the exact signature decides at once: the repeat used to be offered the other one's transaction until that one was final."""
    from datetime import datetime, timezone
    request = _request(tmp_path)
    a_ops = _ops("abcdefghij")
    b_ops = _ops("klmnopqrst")
    a = "a" * 16
    b = "b" * 16
    a_id = ledger_update(request, "alice", a_ops,
        lambda row: confirm._apply_event(row, {"operations": a_ops}, 100, "begin", a),
        register_attempt=a, attempt=a)["action_id"]
    b_id = ledger_update(request, "alice", b_ops,
        lambda row: confirm._apply_event(row, {"operations": b_ops}, 220, "begin", b),
        register_attempt=b, attempt=b)["action_id"]
    tx = "3" * 40
    page = [[1, {"timestamp": datetime.fromtimestamp(100, timezone.utc).isoformat(),
                 "trx_id": tx, "op": a_ops[0]}]]
    confirm.retain_candidates(request, "alice", a_ops, a, page, action_id=a_id)
    open_b = confirm.retain_candidates(request, "alice", b_ops, b, page, action_id=b_id)
    assert open_b["found"] is None and all(item["tx_id"] != tx for item in open_b["matches"])
    def final(row):
        row["final"] = True
    ledger_update(request, "alice", a_ops, final, action_id=a_id, attempt=a)
    separated = confirm.retain_candidates(request, "alice", b_ops, b, page, action_id=b_id)
    assert separated["found"] is None and all(item["tx_id"] != tx for item in separated["matches"])


def test_a_deleted_final_action_still_keeps_its_transaction(tmp_path):
    """Old final actions are deleted and leave only a tombstone: then the maintainer list alone keeps a repeated order from getting their transaction."""
    from datetime import datetime, timezone
    request = _request(tmp_path)
    a_ops, b_ops, a, b, tx = _ops("abcdefghij"), _ops("klmnopqrst"), "a" * 16, "b" * 16, "3" * 40
    a_id = ledger_update(request, "alice", a_ops, lambda row: confirm._apply_event(row, {"operations": a_ops}, 100, "begin", a),
                         register_attempt=a, attempt=a)["action_id"]
    b_id = ledger_update(request, "alice", b_ops, lambda row: confirm._apply_event(row, {"operations": b_ops}, 220, "begin", b),
                         register_attempt=b, attempt=b)["action_id"]
    page = [[1, {"timestamp": datetime.fromtimestamp(100, timezone.utc).isoformat(), "trx_id": tx, "op": a_ops[0]}]]
    confirm.retain_candidates(request, "alice", a_ops, a, page, action_id=a_id)
    path = confirm._ledger_path(request)
    data = confirm._load(path)
    assert a_id in data["__tx_owners__"].values()
    data = {key: row for key, row in data.items() if not (isinstance(row, dict) and row.get("action_id") == a_id)}
    data.setdefault("__final_actions__", {})[a_id] = {"at": 200}
    confirm._store(path, data)
    repeat = confirm.retain_candidates(request, "alice", b_ops, b, page, action_id=b_id)
    kept = [item for item in repeat["matches"] if item["tx_id"] == tx]
    assert repeat["found"] is None and [item["excluded_final_owner"] for item in kept] == [True]


def test_unsafe_digest_migration_retracts_absence_and_keeps_tombstones(tmp_path):
    import json
    request = _request(tmp_path)
    ops = _ops("abcdefghij")
    digest = confirm._digest("alice", ops)
    old = {f"alice:{digest}": {"digest": digest, "first_seen": 1,
                             "attempts": {"a" * 16: {"first_at": 1,
                                                        "expiry": {"status": "absent"}}},
                             "found_by": {"a" * 16: "1" * 40}},
           "__nonce_owners__": {"alice:abcdefghij": [digest, "a" * 16]}}
    (tmp_path / "confirm_ledger.json").write_text(json.dumps(old))
    record = ledger_update(request, "alice", ops, lambda row: row, create=False, attempt="a" * 16)
    assert record["legacy_unsafe"] and record["disputed"]
    assert record["attempts"]["a" * 16]["expiry"]["status"] == "retry"
    data = json.loads((tmp_path / "confirm_ledger.json").read_text())
    assert data["__nonce_owners__"]["alice:abcdefghij"][0] == record["action_id"]
    assert f"alice:action:{record['action_id']}" in data


def test_finality_requires_closed_covered_attempt_and_all_verdicts():
    row = {"attempts": {"a": {"closed_at": 10, "expiry": {"status": "found", "covered": True}}},
           "matches": {"1" * 40: {"eligible": True, "verdicts": [{"state": "confirmed"}]},
                       "2" * 40: {"eligible": True, "verdicts": [{"state": "pending"}]}}}
    assert not confirm._refresh_action_finality(row)
    row["matches"]["2" * 40]["verdicts"] = [{"state": "refused"}]
    assert confirm._refresh_action_finality(row)
    row["attempts"]["b"] = {"first_at": 11}
    assert not confirm._refresh_action_finality(row)


def test_routing_release_predicate_and_crash_replay(tmp_path):
    from ceres import routing_runs_v2 as runs
    from tests.ceres.test_routing_v2_service import _preview
    request = _request(tmp_path)
    player = "fixtureowner"
    with runs.locked(tmp_path, player) as folder:
        record = runs.create(folder, player, _preview(player), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        claim = runs.claim(folder, record, bundle_id, {"sale_dec"}, True)
        ops = claim["operations"]
        attempt = "a" * 16
        action_id = ledger_update(request, player, ops,
            lambda row: confirm._apply_event(row, {"operations": ops}, 100, "begin", attempt),
            register_attempt=attempt, attempt=attempt)["action_id"]
        assert confirm.ledger_routing_release(request, player, ops) is None
        def covered(row):
            row["attempts"][attempt].update(begin_confirmed=True, closed_at=200,
                                              verified_envelope_expiry=300,
                                              expiry={"status": "absent", "covered": True})
        ledger_update(request, player, ops, covered, action_id=action_id, attempt=attempt)
        proof = confirm.ledger_routing_release(request, player, ops)
        assert proof and proof["status"] == "absent"
        record["bundles"][bundle_id]["verified_envelope_expiry"] = 300
        record["bundles"][bundle_id]["claimed_at"] -= runs.TX_EXPIRY_SECONDS + 1
        runs.replay_release(folder, record, lambda _: proof)
        first = record["bundles"][bundle_id]["state"]
        assert first == "stopped"
        run_id = record["run_id"]
        runs._RUNS.pop((player, run_id), None)
        restored = runs.read(folder, player, run_id)
        assert restored["bundles"][bundle_id]["state"] == first
        runs.replay_release(folder, restored, lambda _: proof)
        assert restored["bundles"][bundle_id]["state"] == first


def test_sign_only_envelope_bound_is_server_checked_and_survives_restart(tmp_path):
    """Revision 6 §4: a silent claim needs the exact envelope from a counted head."""
    from datetime import datetime, timezone
    from ceres import routing_runs_v2 as runs
    from tests.ceres.test_routing_v2_service import _preview
    player = "fixtureowner"
    with runs.locked(tmp_path, player) as folder:
        record = runs.create(folder, player, _preview(player), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        claim = runs.claim(folder, record, bundle_id, {"sale_dec"}, True)
        now = int(runs.time.time())
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        head = {"head_block_number": 12345, "head_block_id": "0" * 40, "time": stamp}
        record["bundles"][bundle_id]["prepare_head"] = head
        runs.write(folder, record)
        envelope = {"ref_block_num": 12345, "ref_block_prefix": 0,
                    "expiration": datetime.fromtimestamp(now + 600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
                    "operations": claim["operations"], "extensions": []}
        with pytest.raises(Exception):
            runs.bind_envelope(folder, record, bundle_id, {**envelope, "expiration": stamp})
        with pytest.raises(Exception):
            runs.bind_envelope(folder, record, bundle_id, {**envelope, "operations": []})
        bound = runs.bind_envelope(folder, record, bundle_id, envelope)
        assert bound["bundles"][bundle_id]["verified_envelope_expiry"] == now + 600
        run_id = record["run_id"]
        runs._RUNS.pop((player, run_id), None)
        assert runs.verified_envelope_expiry(tmp_path, player, claim["operations"]) == now + 600
        assert runs.verified_envelope_expiry(tmp_path, player, []) is None


def test_silent_sign_only_release_requires_verified_expiry_and_covered_proof(tmp_path):
    """Revision 6 §4 / OR-1092: an unanswered direct request has no release proof."""
    from ceres import routing_runs_v2 as runs
    from tests.ceres.test_routing_v2_service import _preview
    player = "fixtureowner"
    request = _request(tmp_path)
    with runs.locked(tmp_path, player) as folder:
        record = runs.create(folder, player, _preview(player), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        ops = runs.claim(folder, record, bundle_id, {"sale_dec"}, True)["operations"]
        attempt = "a" * 16
        action = ledger_update(request, player, ops,
            lambda row: confirm._apply_event(row, {"operations": ops}, 100, "begin", attempt),
            register_attempt=attempt, attempt=attempt)["action_id"]
        def covered(row):
            row["attempts"][attempt].update(begin_confirmed=True,
                expiry={"status": "absent", "covered": True})
        ledger_update(request, player, ops, covered, action_id=action, attempt=attempt)
        assert confirm.ledger_routing_release(request, player, ops) is None
        def bound(row):
            row["attempts"][attempt]["verified_envelope_expiry"] = 200
        ledger_update(request, player, ops, bound, action_id=action, attempt=attempt)
        proof = confirm.ledger_routing_release(request, player, ops)
        assert proof and proof["verified_expiry"] == 200
        record["bundles"][bundle_id]["verified_envelope_expiry"] = 200
        runs.replay_release(folder, record, lambda _: proof)
        assert record["bundles"][bundle_id]["state"] == "stopped"


def test_direct_keychain_approval_id_needs_matching_chain_transaction(tmp_path):
    """Revision 6 §4 / OR-1092: callback id alone cannot confirm the claim."""
    from ceres import routing_runs_v2 as runs
    from tests.ceres.test_routing_v2_service import _preview
    player = "fixtureowner"
    with runs.locked(tmp_path, player) as folder:
        record = runs.create(folder, player, _preview(player), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        claim = runs.claim(folder, record, bundle_id, {"sale_dec"}, True)
        assert record["bundles"][bundle_id].get("verified_envelope_expiry") is None
        tx_id = "f" * 40
        runs.attach(folder, record, bundle_id, tx_id)
        runs.reconcile(folder, record, bundle_id, "chain",
                       chain_get=lambda _tx: ({"operations": _ops("othernonce")}, None))
        assert record["bundles"][bundle_id]["chain"] == "mismatch"
        assert record["bundles"][bundle_id]["state"] == "outcome_unknown"
        # Only the exact transaction reported by Hive can advance the claim.
        record["call_budget"]["last_read"].clear()  # admit the next scheduled probe
        runs.reconcile(folder, record, bundle_id, "chain",
                       chain_get=lambda seen: ({"operations": claim["operations"]}, None) if seen == tx_id else (None, "not_found"))
        assert record["bundles"][bundle_id]["chain"] == "included"


def test_by_id_budget_fences_physical_hive_call_before_transport(tmp_path):
    import json
    import time
    from ceres import hive_rpc
    request = _request(tmp_path)
    now = time.time()
    (tmp_path / "confirm_ledger.json").write_text(json.dumps({
        "__accounts__": {"alice": {"by_id_calls": [now] * 240}}}))
    assert confirm.charge_account_read(request, "alice", "V") is False
    token = hive_rpc.BY_ID_ADMIT.set(lambda: confirm.charge_account_read(request, "alice", "V"))
    try:
        with pytest.raises(hive_rpc._NodeUnavailable, match="budget"):
            hive_rpc._answer_at("api.hive.blog", "condenser_api.get_transaction", ["1" * 40])
    finally:
        hive_rpc.BY_ID_ADMIT.reset(token)


def test_wallet_callback_tx_owner_is_bound_before_history_and_survives_reload(tmp_path):
    request = _request(tmp_path)
    tx = "1" * 40
    first, second = _ops("abcdefghij"), _ops("klmnopqrst")
    a, b = "a" * 16, "b" * 16
    def begin(ops, attempt):
        return ledger_update(request, "alice", ops,
            lambda row: confirm._apply_event(row, {"operations": ops}, 100, "begin", attempt),
            register_attempt=attempt, attempt=attempt)
    a_begin = begin(first, a)
    b_begin = begin(second, b)
    def callback(ops, attempt, action_id, token):
        return ledger_update(_request(tmp_path), "alice", ops,
            lambda row: confirm._apply_event(row, {"operations": ops,
                "begin_token": token}, 101, "answered", attempt),
            action_id=action_id, attempt=attempt, wallet_tx_id=tx)
    callback(first, a, a_begin["action_id"], a_begin["begin_token"])
    assert confirm._load(confirm._ledger_path(request))["__wallet_tx_owners__"]["alice:" + tx] == [a_begin["action_id"], a]
    with pytest.raises(HTTPException) as conflict:
        callback(second, b, b_begin["action_id"], b_begin["begin_token"])
    assert conflict.value.status_code == 409


def test_retained_first_hit_ends_duplicate_watch_only_after_complete_coverage():
    tx = "1" * 40
    row = {"action_id": "a" * 32, "found": tx, "matches": {tx: {"eligible": True,
           "excluded_final_owner": False, "verdicts": [{"state": "confirmed"}]}},
           "attempts": {"b" * 16: {"gen": 0, "expiry": {"run": "scan"},
           "begin_at": 100, "begin_confirmed": True, "closed_at": 110}}}
    apply = confirm.expiry_settle({"status": "absent", "covered": True}, "b" * 16, "scan", 0)
    assert apply(row) == {"found": tx, "covered": True}
    expiry = row["attempts"]["b" * 16]["expiry"]
    assert expiry["status"] == "found" and expiry["tx_id"] == tx and expiry["covered"] is True


def _signed(request, nonce, attempt, now, action_id=None, answered=True):
    """One signing through the real ledger: begin and, when asked, the wallet's answer."""
    ops = _ops(nonce)
    out = ledger_update(request, "alice", ops, lambda row: confirm._apply_event(row, {"operations": ops}, now, "begin", attempt),
                        register_attempt=attempt, attempt=attempt, action_id=action_id)
    if answered:
        ledger_update(request, "alice", ops, lambda row: confirm._apply_event(row, {"operations": ops}, now, "answered", attempt),
                      attempt=attempt, action_id=out["action_id"])
    return out


def test_an_action_signed_twice_does_not_stop_the_search_for_the_others(tmp_path):
    import json
    import time
    from datetime import datetime, timezone
    request, now, tx = _request(tmp_path), time.time(), "3" * 40
    twice = _signed(request, "abcdefghij", "a" * 16, now)
    _signed(request, "klmnopqrst", "b" * 16, now, twice["action_id"])
    wanted = _signed(request, "mnopqrstuv", "c" * 16, now, answered=False)
    page = [[1, {"timestamp": datetime.fromtimestamp(now + 5, timezone.utc).isoformat(), "trx_id": tx, "op": _ops("mnopqrstuv")[0]}]]
    confirm.retain_account_page(request, "alice", page)
    saved = json.loads((tmp_path / "confirm_ledger.json").read_text())
    assert saved[f"alice:action:{wanted['action_id']}"]["found"] == tx
    assert saved["__tx_owners__"][f"alice:{tx}"] == wanted["action_id"]


def test_many_earlier_signings_do_not_use_up_the_quick_reads(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(confirm, "time", SimpleNamespace(time=lambda: clock.now))
    request = _request(tmp_path)
    for index in range(60):
        assert _signed(request, f"n{index:09d}", f"{index:016x}", clock.now)["overflow"] is False
        clock.now += 60
    # A burst within the same moments is still held back, and is free again once those reads are over.
    burst = [_signed(request, f"b{index:09d}", f"b{index:015x}", clock.now)["overflow"] for index in range(40)]
    assert burst[0] is False and burst[-1] is True
    clock.now += 3700
    assert _signed(request, "zzzzzzzzzz", "f" * 16, clock.now)["overflow"] is False


def test_reservations_from_before_the_rule_end_and_the_search_goes_on():
    budget = _budget()
    budget["fast_remaining"] = {f"old{index}": 10 for index in range(36)}
    row = {"action_id": "a" * 32, "attempts": {"a": {"first_at": 0, "fast_anchor": 0, "fast_index": 0, "read_mode": "fast"}}}
    confirm._trim_account_budget(budget, 0)
    assert len(budget["fast_remaining"]) == 36
    confirm._trim_account_budget(budget, confirm.FAST_RESERVE_S)
    assert budget["fast_remaining"] == {} == budget["fast_expires"]
    assert confirm._account_read_plan(row, budget, "a", 200)["read"] == "tail"


def test_a_repeated_action_is_not_credited_with_the_other_ones_transaction(tmp_path):
    import json
    import time
    from datetime import datetime, timezone
    request, now, tx = _request(tmp_path), time.time(), "4" * 40
    silent = _signed(request, "abcdefghij", "a" * 16, now, answered=False)
    later_ops = _ops("klmnopqrst")
    later = _signed(request, "klmnopqrst", "b" * 16, now)
    ledger_update(request, "alice", later_ops,
                  lambda row: confirm._apply_event(row, {"operations": later_ops, "begin_token": later["begin_token"]}, now, "answered", "b" * 16),
                  attempt="b" * 16, action_id=later["action_id"], wallet_tx_id=tx)
    page = [[1, {"timestamp": datetime.fromtimestamp(now + 5, timezone.utc).isoformat(), "trx_id": tx, "op": later_ops[0]}]]
    confirm.retain_account_page(request, "alice", page)
    saved = json.loads((tmp_path / "confirm_ledger.json").read_text())
    first, second = (saved[f"alice:action:{item['action_id']}"] for item in (silent, later))
    assert not first.get("found") and not first.get("disputed")
    assert second["found"] == tx and not second.get("disputed")


def test_a_shared_page_is_read_once_before_the_lock_whatever_the_number_of_open_actions(tmp_path, monkeypatch):
    """Every account shares the ledger lock: comparing inside it made other players' begins miss their 2.5 s."""
    import time
    from datetime import datetime, timezone
    request, now, amount = _request(tmp_path), time.time(), 30
    for index in range(amount):
        _signed(request, f"n{index:09d}", f"{index:016x}", now)
    page = [[index, {"timestamp": datetime.fromtimestamp(now + 5, timezone.utc).isoformat(), "trx_id": f"{index + 1:040x}",
                     "op": _ops(f"p{index:09d}")[0]}] for index in range(50)]
    calls = {"page": 0, "locked": 0}
    canonical, semantic, load = confirm._canonical, confirm._semantic, confirm._load
    state = {"locked": False}

    def counted(function):
        def call(*args):
            calls["locked" if state["locked"] else "page"] += 1
            return function(*args)
        return call

    def loaded(path):
        state["locked"] = True
        return load(path)
    monkeypatch.setattr(confirm, "_canonical", counted(canonical))
    monkeypatch.setattr(confirm, "_semantic", counted(semantic))
    monkeypatch.setattr(confirm, "_load", loaded)
    confirm.retain_account_page(request, "alice", page)
    assert calls["page"] <= 3 * len(page)          # once for the page, not once per action
    assert calls["locked"] <= 6 * amount           # each action's own operations only, not the page again


def test_late_answers_never_reserve_more_quick_reads_than_the_hour_allows(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(confirm, "time", SimpleNamespace(time=lambda: clock.now))
    request = _request(tmp_path)

    def used():
        budget = confirm._load(confirm._ledger_path(request))["__accounts__"]["alice"]
        return len(budget["fast_calls"]) + sum(budget["fast_remaining"].values())
    early = [_signed(request, f"a{index:09d}", f"a{index:015x}", clock.now, answered=False) for index in range(18)]
    assert used() == 360
    clock.now += confirm.EXPIRY_AFTER_S + 1
    for index in range(18):
        assert _signed(request, f"b{index:09d}", f"b{index:015x}", clock.now, answered=False)["overflow"] is False
    for index, begun in enumerate(early):
        ops, attempt = _ops(f"a{index:09d}"), f"a{index:015x}"
        ledger_update(request, "alice", ops, lambda row: confirm._apply_event(row, {"operations": ops}, clock.now, "answered", attempt),
                      attempt=attempt, action_id=begun["action_id"])
        assert used() <= 360


def test_an_attempt_without_quick_reads_is_asked_back_at_the_slow_pace():
    row = {"action_id": "a" * 32, "first_seen": 0, "attempts": {"a": {"first_at": 0, "fast_anchor": 0, "fast_index": 0, "read_mode": "fast"}}}
    assert confirm._next_in(row, "a", 1, {}) > confirm.RECHECK_S
    assert confirm._next_in(row, "a", 0, {"fast_remaining": {"a" * 32 + ":a": 5}}) == 0


def test_a_budget_that_began_with_another_kind_of_read_can_search():
    budget = {"by_id_calls": [1]}
    row = {"action_id": "a" * 32, "attempts": {"a": {"first_at": 0, "read_mode": "overflow"}}}
    assert confirm._account_read_plan(row, budget, "a", 10)["read"] == "tail"


def test_two_equal_actions_never_share_one_transaction_whichever_is_compared_first(tmp_path):
    """1.16.2: two equal work orders differ only in their nonce. One reached Hive, neither wallet answer had an id."""
    import json
    import time
    from datetime import datetime, timezone
    now, tx = time.time(), "5" * 40
    for number, order in enumerate((("abcdefghij", "klmnopqrst"), ("klmnopqrst", "abcdefghij"))):
        folder = tmp_path / str(number)
        folder.mkdir()
        request = _request(folder)
        ids = {nonce: _signed(request, nonce, letter * 16, now, answered=False)["action_id"] for nonce, letter in zip(order, "ab")}
        page = [[1, {"timestamp": datetime.fromtimestamp(now + 5, timezone.utc).isoformat(), "trx_id": tx, "op": _ops("abcdefghij")[0]}]]
        confirm.retain_account_page(request, "alice", page)
        ledger = json.loads(confirm._ledger_path(request).read_text())
        found = {row["action_id"]: row.get("found") for key, row in ledger.items() if key.startswith("alice:action:")}
        assert found[ids["abcdefghij"]] == tx
        assert not found[ids["klmnopqrst"]]
