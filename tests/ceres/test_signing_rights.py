"""The right to sign a staged change is handed out once (library/plans/online-profile-2026-12-28.md, section 4). Simulated wallet and simulated Hive only."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from ceres import changes_store as cs
from ceres import signing_rights as sr
from tests.ceres.test_changes_store import A, clock, listed, order, refused, run, step  # noqa: F401 (clock is a fixture)

DESK, PHONE = "desk-page-000000001", "phone-page-00000001"
TX = "ab" * 20


def operations(nonce="A1b2C3d4E5"):
    return [["custom_json", {"id": "sm_place_work_order", "required_auths": [A], "required_posting_auths": [],
                             "json": json.dumps({"plot_id": 9, "symbol": "DREIDAK", "qty": 5, "n": nonce})}]]


@pytest.fixture
def staged(tmp_path, clock):
    item = listed(run(tmp_path, step("set", "o:1", data=order())))["o:1"]
    return {"id": "o:1", "version": item["version"]}


def call(root, action, right="right-000000000001", page=DESK, **body):
    return sr.act(root, A, {"action": action, "right": right, "page": page, **body})


def ask(root, staged, right="right-000000000001", page=DESK, wallet="signs", nonce="A1b2C3d4E5", **more):
    return call(root, "ask", right, page, wallet=wallet, items=[staged], operations=operations(nonce), **more)


def no(code, fn, *args, **kwargs):
    with pytest.raises(cs.ChangeRefusal) as caught:
        fn(*args, **kwargs)
    assert caught.value.code == code, (caught.value.code, str(caught.value))


def row(index, stamp, ops=None):
    tx = f"{index:040x}"
    op = ops[0] if ops else ["custom_json", {"id": "other", "required_auths": [], "required_posting_auths": [A], "json": "{}"}]
    return [index, {"trx_id": tx, "timestamp": datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "op": op}]


@pytest.mark.parametrize("part", range(4))
def test_two_devices_ask_at_the_same_moment_200_times_and_one_gets_it(part, tmp_path, clock):
    for round_ in range(50):
        item = listed(run(tmp_path, step("set", f"o:r{round_}", data=order())))[f"o:r{round_}"]
        target = {"id": item["id"], "version": item["version"]}

        def one(page, right):
            try:
                return ask(tmp_path, target, right=f"{right}-{round_:012d}", page=page, nonce=f"{right[:4]}{round_:06d}")[0]
            except cs.ChangeRefusal as refusal:
                return refusal.code
        with ThreadPoolExecutor(2) as pool:
            answers = list(pool.map(one, (DESK, PHONE), ("desk", "phon")))
        assert sorted(map(str, answers)).count("signing") == 1 and sum(isinstance(item, dict) for item in answers) == 1, (round_, answers)
        right = next(item["right"] for item in answers if isinstance(item, dict))
        sr.act(tmp_path, A, {"action": "finish", "right": right, "page": DESK if right.startswith("desk") else PHONE, "outcome": "placed", "tx_id": TX})


def test_a_placed_change_leaves_the_list_and_can_never_be_signed_or_added_again(tmp_path, clock, staged):
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    _a, view, _t = call(tmp_path, "finish", outcome="placed", tx_id=TX)
    assert view["changes"] == [] and view["signing"] == []
    no("removed", ask, tmp_path, staged, right="right-000000000002", page=PHONE)
    refused(tmp_path, "removed", step("set", "o:1", data=order()))


def test_an_equal_order_from_an_old_browser_waits_for_an_answer_even_after_the_first_was_placed(tmp_path, clock, staged):
    ask(tmp_path, staged)
    call(tmp_path, "finish", outcome="placed", tx_id=TX)
    report, view, _tag = cs.import_record(tmp_path, A, "order-plans", json.dumps({"drafts": [{"id": "z", **order()}]}))
    assert report["double"] == 1 and listed(view)["o:z"]["hold"] == "double"


def test_every_call_may_be_repeated_when_its_answer_was_lost(tmp_path, clock, staged):
    ask(tmp_path, staged); ask(tmp_path, staged)
    for _ in range(2):
        call(tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    for _ in range(2):
        assert call(tmp_path, "finish", outcome="placed", tx_id=TX)[1]["changes"] == []
    no("taken_back", ask, tmp_path, staged)


def test_a_declined_signature_stages_the_change_again(tmp_path, clock, staged):
    ask(tmp_path, staged)
    view = call(tmp_path, "finish", outcome="not_sent")[1]
    assert [item["id"] for item in view["changes"]] == ["o:1"]
    ask(tmp_path, staged, right="right-000000000002", page=PHONE)


def test_a_change_that_is_being_signed_cannot_be_edited_or_removed(tmp_path, clock, staged):
    ask(tmp_path, staged)
    refused(tmp_path, "signing", step("set", "o:1", staged["version"], order(qty=9)))
    refused(tmp_path, "signing", step("remove", "o:1", staged["version"]))


def test_a_computer_that_disappears_frees_the_change_and_is_refused_when_it_wakes_up(tmp_path, clock, staged):
    ask(tmp_path, staged)
    clock["t"] += 119
    no("signing", ask, tmp_path, staged, right="right-000000000002", page=PHONE)
    clock["t"] += 2
    ask(tmp_path, staged, right="right-000000000002", page=PHONE)
    no("taken_back", call, tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    no("taken_back", call, tmp_path, "beat")


def test_a_refresh_frees_it_at_once_but_never_the_other_devices(tmp_path, clock, staged):
    other = listed(run(tmp_path, step("set", "o:2", data=order())))["o:2"]
    ask(tmp_path, staged)
    ask(tmp_path, {"id": "o:2", "version": other["version"]}, right="right-000000000002", page=PHONE, wallet="sends", nonce="ZZZZZZZZZZ")
    view = sr.act(tmp_path, A, {"action": "gone", "page": DESK})[1]
    assert [item["page"] for item in view["signing"]] == [PHONE]
    no("taken_back", call, tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)


def test_a_sent_transaction_is_ended_by_hive_only(tmp_path, clock, staged):
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    sr.act(tmp_path, A, {"action": "gone", "page": DESK})
    asked = []

    def hive(answer):
        def read(tx_id, bound):
            asked.append(tx_id)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return read
    for answer in (("unknown", None), RuntimeError("down"), ("expired", None), (None, None)):   # "expired" before the expiration is no proof either
        clock["t"] += 100
        assert sr.look(tmp_path, A, transaction=hive(answer))[0]["signing"], answer
    no("signing", ask, tmp_path, staged, right="right-000000000002", page=PHONE)
    count = len(asked)
    sr.look(tmp_path, A, transaction=hive(("expired", None)))
    assert len(asked) == count   # at most once a minute
    clock["t"] += 700
    view = sr.look(tmp_path, A, transaction=hive(("expired", None)))[0]
    assert view["signing"] == [] and [item["id"] for item in view["changes"]] == ["o:1"]


def test_a_sent_transaction_found_on_hive_is_finished(tmp_path, clock, staged):
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    sr.act(tmp_path, A, {"action": "gone", "page": DESK})
    view = sr.look(tmp_path, A, transaction=lambda *_: ("included", 5))[0]
    assert view["changes"] == [] and view["signing"] == []


def test_a_phone_request_is_paused_until_the_history_proves_it_never_arrived(tmp_path, clock, staged):
    start = clock["t"]
    ask(tmp_path, staged, page=PHONE, wallet="sends")
    sr.act(tmp_path, A, {"action": "gone", "page": PHONE})
    no("paused", ask, tmp_path, staged, right="right-000000000002")

    def history(rows):
        return lambda *_: rows
    quiet = [row(0, start - 500)]
    busy = [row(0, start - 500), row(1, start + 4000)]

    def broken(*_args):
        raise RuntimeError("no node")
    for wait, rows in ((100, busy), (2000, busy), (2000, quiet)):   # too early, too early, no newer own operation
        clock["t"] += wait
        assert sr.look(tmp_path, A, history=history(rows))[0]["signing"][0]["state"] == "paused"
    clock["t"] += 100
    assert sr.look(tmp_path, A, history=broken)[0]["signing"]
    clock["t"] += 100
    view = sr.look(tmp_path, A, history=history(busy))[0]
    assert view["signing"] == [] and [item["id"] for item in view["changes"]] == ["o:1"]


def test_a_phone_request_that_was_approved_later_is_found_and_finished(tmp_path, clock, staged):
    start = clock["t"]
    ask(tmp_path, staged, page=PHONE, wallet="sends")
    clock["t"] += 200
    view = sr.look(tmp_path, A, history=lambda *_: [row(0, start - 500), row(1, start + 150, operations())])[0]
    assert view["changes"] == [] and view["signing"] == []


def test_a_paused_change_may_be_removed_and_staged_again_and_the_late_proof_leaves_the_new_one_alone(tmp_path, clock, staged):
    start = clock["t"]
    ask(tmp_path, staged, page=PHONE, wallet="sends")
    sr.act(tmp_path, A, {"action": "gone", "page": PHONE})
    refused(tmp_path, "signing", step("set", "o:1", staged["version"], order(qty=9)))
    view = run(tmp_path, step("remove", "o:1", staged["version"]), step("set", "o:new", data=order()))
    new = listed(view)["o:new"]
    ask(tmp_path, {"id": "o:new", "version": new["version"]}, right="right-000000000002", nonce="BBBBBBBBBB")
    clock["t"] += 60
    view = sr.look(tmp_path, A, history=lambda *_: [row(0, start - 500), row(1, start + 5, operations())])[0]
    assert set(listed(view)) == {"o:new"} and len(view["signing"]) == 1


def test_the_page_that_slept_is_believed_when_it_reports_placed(tmp_path, clock, staged):
    ask(tmp_path, staged)
    clock["t"] += 200
    ask(tmp_path, staged, right="right-000000000002", page=PHONE)   # freed after two minutes and taken by the phone
    view = call(tmp_path, "finish", outcome="placed", tx_id=TX)[1]
    assert view["changes"] == []
    no("removed", call, tmp_path, "send", right="right-000000000002", page=PHONE, tx_id=TX, expires=clock["t"] + 600)


def test_a_step_that_is_not_the_last_transaction_of_a_change_keeps_it(tmp_path, clock, staged):
    ask(tmp_path, staged, final=False)
    assert call(tmp_path, "finish", outcome="placed", tx_id=TX)[1]["changes"]
    ask(tmp_path, staged, right="right-000000000002", nonce="CCCCCCCCCC")
    assert not call(tmp_path, "finish", right="right-000000000002", outcome="placed", tx_id=TX)[1]["changes"]


def test_nobody_ends_or_uses_the_right_of_another_page(tmp_path, clock, staged):
    ask(tmp_path, staged)
    no("taken_back", call, tmp_path, "finish", page=PHONE, outcome="not_sent")
    no("taken_back", call, tmp_path, "send", page=PHONE, tx_id=TX, expires=clock["t"] + 600)
    assert "right-000000000001" not in json.dumps(cs.read(tmp_path, A)[0])


def test_an_order_that_waits_for_keep_or_remove_is_not_signed(tmp_path, clock, staged):
    _r, view, _t = cs.import_record(tmp_path, A, "order-plans", json.dumps({"drafts": [{"id": "z", **order()}]}))
    double = listed(view)["o:z"]
    no("needs_choice", ask, tmp_path, {"id": "o:z", "version": double["version"]})


def test_the_start_of_a_signing_names_its_right_or_none(tmp_path, clock, staged):
    assert sr.check_begin(tmp_path, A, None, operations()).startswith("Ceres was updated")
    assert sr.check_begin(tmp_path, A, "none", operations()) is None
    assert sr.check_begin(tmp_path, A, "right-000000000001", operations()) == sr.TAKEN
    ask(tmp_path, staged)
    assert sr.check_begin(tmp_path, A, "right-000000000001", operations()) is None
    assert sr.check_begin(tmp_path, A, "right-000000000001", operations("DDDDDDDDDD")) == sr.TAKEN


def test_a_crash_between_the_two_files_leaves_the_change_held(tmp_path, clock, staged, monkeypatch):
    ask(tmp_path, staged)
    monkeypatch.setattr(sr, "_save", lambda *_: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        call(tmp_path, "finish", outcome="placed", tx_id=TX)
    monkeypatch.undo()
    monkeypatch.setattr(cs, "_now", lambda: clock["t"])
    no("removed", ask, tmp_path, staged, right="right-000000000002", page=PHONE)
    assert call(tmp_path, "finish", outcome="placed", tx_id=TX)[1]["signing"] == []


def test_the_first_step_of_a_moved_card_is_held_but_its_move_stays_staged(tmp_path, staged, clock):
    move = listed(run(tmp_path, step("set", "m:deed-1|worker|0", data={"action": "stake", "asset_ref": "C-1", "deed_uid": "deed-1", "group_id": "worker", "slot_index": 0})))["m:deed-1|worker|0"]
    first = {"id": move["id"], "version": move["version"], "stays": True}
    call(tmp_path, "ask", wallet="signs", items=[first, staged], operations=operations())
    no("signing", ask, tmp_path, {"id": move["id"], "version": move["version"]}, right="right-000000000002", page=PHONE, nonce="Z1b2C3d4E5")
    call(tmp_path, "finish", outcome="placed", tx_id=TX)
    assert list(listed(cs.read(tmp_path, A)[0])) == [move["id"]]      # the order is done, the move waits for its own stake
    ask(tmp_path, {"id": move["id"], "version": move["version"]}, right="right-000000000003", nonce="Y1b2C3d4E5")


def test_not_sent_never_frees_what_was_allowed_to_leave(tmp_path, clock, staged):
    """Another tab's refresh can mark the saved transaction as cancelled in the moment it goes out. Only Hive ends it then."""
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    assert call(tmp_path, "finish", outcome="not_sent")[0]["state"] == "sending"
    no("signing", ask, tmp_path, staged, right="right-000000000002", page=PHONE)
    sr.look(tmp_path, A, transaction=lambda tx, bound: ("included", 5))
    assert "o:1" not in listed(cs.read(tmp_path, A)[0])


def test_refused_by_the_game_stays_staged_and_is_free_again(tmp_path, clock, staged):
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=clock["t"] + 600)
    assert call(tmp_path, "finish", outcome="refused", tx_id=TX)[0]["state"] == "done"
    assert "o:1" in listed(cs.read(tmp_path, A)[0])
    ask(tmp_path, staged, right="right-000000000002", nonce="Z9y8X7w6V5")


def test_a_phone_that_never_answered_is_paused_not_free(tmp_path, clock, staged):
    ask(tmp_path, staged, wallet="sends")
    call(tmp_path, "leave")
    no("paused", ask, tmp_path, staged, right="right-000000000002")


def test_an_ask_that_arrives_after_its_own_end_is_not_given(tmp_path, clock, staged):
    call(tmp_path, "finish", outcome="not_sent")
    no("taken_back", ask, tmp_path, staged)
    ask(tmp_path, staged, right="right-000000000002")


def test_only_the_same_page_may_take_the_second_step_and_never_with_the_same_operations(tmp_path, clock):
    move = {"deed_uid": "D-1", "group_id": "worker", "slot_index": 0, "action": "replace", "asset_ref": "C-2", "evict_asset_ref": "C-1"}
    item = listed(run(tmp_path, step("set", "m:D-1|worker|0", data=move)))["m:D-1|worker|0"]
    target = {"id": item["id"], "version": item["version"]}
    ask(tmp_path, {**target, "stays": True})
    no("signing", ask, tmp_path, target, right="right-000000000002")                                        # the same operations
    no("signing", ask, tmp_path, target, right="right-000000000002", page=PHONE, nonce="Z9y8X7w6V5")
    ask(tmp_path, target, right="right-000000000002", nonce="Z9y8X7w6V5")
    no("signing", ask, tmp_path, target, right="right-000000000003", nonce="K1l2M3n4O5")


def test_a_work_order_never_has_a_second_step(tmp_path, clock, staged):
    ask(tmp_path, {**staged, "stays": True})
    no("signing", ask, tmp_path, staged, right="right-000000000002", nonce="Z9y8X7w6V5")


def test_a_sent_transaction_that_hive_forgot_is_decided_by_the_history_and_can_be_removed(tmp_path, clock, staged):
    """Nobody opened Ceres for days: Hive no longer knows the transaction, so it never says "expired"."""
    start = clock["t"]
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=start + 600)

    def look(rows):
        clock["t"] += sr.LOOK_CLAIM_S + 1
        return sr.look(tmp_path, A, transaction=lambda *_args: ("unknown", None), history=lambda *_args: rows)[0]
    clock["t"] = start + 1200
    assert look([row(7, start + 1100)])["signing"][0]["state"] == "sending"   # too early: Hive must say it itself
    refused(tmp_path, "signing", step("remove", "o:1", version=staged["version"]))
    clock["t"] = start + 3 * 86400
    view = look([row(6, start - 5000), row(7, start + 100)])   # nothing newer than the transaction itself: no proof
    assert view["signing"][0]["state"] == "overdue" and view["changes"]
    no("signing", ask, tmp_path, staged, right="right-000000000002", page=PHONE)
    view = look([row(6, start - 5000), row(7, start + 100), row(8, start + 86400)])
    assert view["signing"] == [] and [item["id"] for item in view["changes"]] == ["o:1"]
    ask(tmp_path, staged, right="right-000000000002", page=PHONE)


def test_an_overdue_change_may_be_removed_and_one_found_in_the_history_is_done(tmp_path, clock, staged):
    start = clock["t"]
    ask(tmp_path, staged)
    call(tmp_path, "send", tx_id=TX, expires=start + 600)
    clock["t"] = start + 86400
    view, _tag = sr.look(tmp_path, A, transaction=lambda *_args: ("unknown", None),
                         history=lambda *_args: [row(6, start - 500), row(7, start + 30, operations()), row(8, start + 80000)])
    assert view["changes"] == [] and view["signing"] == []
    item = listed(run(tmp_path, step("set", "o:2", data=order())))["o:2"]
    ask(tmp_path, {"id": "o:2", "version": item["version"]}, right="right-000000000003", nonce="Z1b2C3d4E5")
    call(tmp_path, "send", right="right-000000000003", tx_id="cd" * 20, expires=clock["t"] + 600)
    clock["t"] += 600 + sr.OVERDUE_S + 1
    assert run(tmp_path, step("remove", "o:2", version=item["version"]))["changes"] == []
