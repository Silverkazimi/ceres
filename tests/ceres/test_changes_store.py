"""One state for all staged changes (maintainer, 28 Dec 2026): the store on the production server. library/plans/online-profile-2026-12-28.md, sections 2, 3 and 6."""
import json

import pytest

from ceres import changes_store as cs
from ceres import player_space

A = "alice"


@pytest.fixture
def clock(monkeypatch):
    now = {"t": 1_800_000_000.0}
    monkeypatch.setattr(cs, "_now", lambda: now["t"])
    return now


def move(deed="d1", slot=0, card="c1", action="stake", **extra):
    return {"deed_uid": deed, "group_id": "worker", "slot_index": slot, "action": action, "asset_ref": card, "created_at": "2026-12-01T00:00:00Z", **extra}


def order(deed="d1", qty=5):
    return {"deedUid": deed, "body": {"symbol": "DREIDAK", "qty": qty}, "label": f"{qty} DREIDAK"}


_n = iter(range(10**9))


def step(kind, change_id, version=0, data=None, **extra):
    return {"op_id": f"op{next(_n)}", "type": kind, "id": change_id, "version": version, **({"data": data} if data is not None else {}), **extra}


def run(root, *ops):
    return cs.apply_ops(root, A, list(ops))[0]


def listed(view):
    return {item["id"]: item for item in view["changes"]}


def refused(root, code, *ops):
    with pytest.raises(cs.ChangeRefusal) as caught:
        run(root, *ops)
    assert caught.value.code == code, (caught.value.code, str(caught.value))
    return caught.value


def test_two_devices_add_different_changes_and_both_stay(tmp_path, clock):
    run(tmp_path, step("set", "o:1", data=order()))
    view = run(tmp_path, step("set", "m:d1|worker|0", data=move()))
    assert set(listed(view)) == {"o:1", "m:d1|worker|0"}
    assert json.loads((tmp_path / "player-space" / A / "changes.json").read_text())["revision"] == 2


def test_the_first_save_of_the_same_change_wins_and_the_second_device_gets_the_current_one(tmp_path, clock):
    first = listed(run(tmp_path, step("set", "o:1", data=order())))["o:1"]
    run(tmp_path, step("set", "o:1", first["version"], order(qty=6)))
    error = refused(tmp_path, "stale", step("set", "o:1", first["version"], order(qty=7)))
    assert listed(error.current)["o:1"]["data"]["body"]["qty"] == 6
    refused(tmp_path, "stale", step("remove", "o:1", first["version"]))


def test_a_repeated_save_counts_once(tmp_path, clock):
    op = step("set", "o:1", data=order())
    first, again = run(tmp_path, op), run(tmp_path, op)
    assert first["changes"] == again["changes"] and first["revision"] == again["revision"]


def test_a_batch_is_all_or_nothing(tmp_path, clock):
    refused(tmp_path, "removed", step("set", "o:1", data=order()), step("set", "o:2", 9, order()))
    assert cs.read(tmp_path, A)[0]["changes"] == []


def test_the_last_save_of_a_closed_page_keeps_what_can_be_kept(tmp_path, clock):
    """Review of 1.18.0: nobody is left to send the rest again, so one refused step must not take the others with it."""
    old = listed(run(tmp_path, step("set", "o:1", data=order())))["o:1"]
    run(tmp_path, step("set", "o:1", old["version"], order(qty=6)))
    ops = [step("set", "o:1", old["version"], order(qty=7)), step("set", "o:2", data=order()), step("set", "o:3", data=order())]
    refused(tmp_path, "stale", *ops)
    view = cs.apply_ops(tmp_path, A, ops, leaving=True)[0]
    assert {key: row["data"]["body"]["qty"] for key, row in listed(view).items()} == {"o:1": 6, "o:2": 5, "o:3": 5}


@pytest.mark.parametrize("swap", [False, True])
def test_a_partly_refused_last_save_never_takes_a_saved_card_out_of_its_place(tmp_path, clock, swap):
    first = listed(run(tmp_path, step("set", "m:d1|worker|0", data=move()), step("set", "m:d9|worker|9", data=move("d9", 9, "c9"))))
    leave = (step("set", "m:d1|worker|0", first["m:d1|worker|0"]["version"], move(card="c2")) if swap
             else step("remove", "m:d1|worker|0", first["m:d1|worker|0"]["version"]))
    ops = [step("set", "m:d9|worker|9", 0, move("d9", 9, "c1")), step("set", "m:d3|worker|3", data=move("d3", 3, "c3")), leave]   # c1's new place was taken meanwhile
    view = listed(cs.apply_ops(tmp_path, A, ops, leaving=True)[0])
    assert {key: row["data"]["asset_ref"] for key, row in view.items()} == {"m:d1|worker|0": "c1", "m:d9|worker|9": "c9", "m:d3|worker|3": "c3"}
    whole = [step("remove", "m:d1|worker|0", view["m:d1|worker|0"]["version"]), step("set", "m:d4|worker|4", data=move("d4", 4, "c1"))]
    assert set(listed(cs.apply_ops(tmp_path, A, whole, leaving=True)[0])) == {"m:d4|worker|4", "m:d9|worker|9", "m:d3|worker|3"}


def test_a_removed_order_never_returns_but_a_slot_can_be_staged_again_with_a_new_version(tmp_path, clock):
    view = listed(run(tmp_path, step("set", "o:1", data=order()), step("set", "m:d1|worker|0", data=move())))
    run(tmp_path, step("remove", "o:1", view["o:1"]["version"]), step("remove", "m:d1|worker|0", view["m:d1|worker|0"]["version"]))
    refused(tmp_path, "removed", step("set", "o:1", data=order()))
    again = listed(run(tmp_path, step("set", "m:d1|worker|0", data=move())))["m:d1|worker|0"]
    assert again["version"] > view["m:d1|worker|0"]["version"]
    assert [row["change"]["id"] for row in json.loads((tmp_path / "player-space" / A / "changes-log.json").read_text())["rows"]] == ["o:1", "m:d1|worker|0"]


def test_one_place_per_card_also_inside_a_swap_batch(tmp_path, clock):
    first = listed(run(tmp_path, step("set", "m:d1|worker|0", data=move())))["m:d1|worker|0"]
    assert refused(tmp_path, "card_used", step("set", "m:d2|worker|1", data=move("d2", 1))).change_id == "m:d2|worker|1"   # the new one, so the page drops only that
    view = run(tmp_path, step("set", "m:d2|worker|1", data=move("d2", 1)), step("remove", "m:d1|worker|0", first["version"]))
    assert set(listed(view)) == {"m:d2|worker|1"}


@pytest.mark.parametrize("change_id,data", [
    ("m:d1|worker|1", move()), ("m:d1|worker|0", move(action="fly")), ("m:d1|worker|0", move(card=None)), ("b:d1", {"deed_uid": "d2", "target": "farm"}),
    ("l:d1", {"deed_uid": "d1", "action": "sell"}), ("c:cc-1", {"version": 2, "state": "planned"}), ("o:1", {"body": {}}), ("x:1", {}), ("o:<b>", order()),
    ("p:WOOD|" + "a" * 40, {"rest": 0, "dec": 1, "tx_id": "a" * 40}), ("o:1", {**order(), "big": "x" * 300_000}), ("o:1", {**order(), "n": float("nan")}),
])
def test_content_that_does_not_fit_its_id_is_refused(tmp_path, clock, change_id, data):
    with pytest.raises(cs.ChangeRefusal):
        run(tmp_path, step("set", change_id, data=data))
    assert not (tmp_path / "player-space" / A / "changes.json").exists()


def test_the_old_atlas_copy_is_taken_over_once_and_stays_as_an_archive(tmp_path, clock):
    player_space.write(tmp_path, A, "staged", {"plans": {"d1|worker|0": move()}, "worksites": {"d2": {"deed_uid": "d2", "target": "farm", "created_at": "2026-12-01T00:00:00Z"}},
                                               "removed": {"d3|worker|0": "2026-12-02T00:00:00Z"}}, if_match=None, create_only=True)
    assert set(listed(cs.read(tmp_path, A)[0])) == {"m:d1|worker|0", "b:d2"}
    view = listed(run(tmp_path, step("set", "o:1", data=order())))
    run(tmp_path, step("remove", "b:d2", view["b:d2"]["version"]))
    assert set(listed(cs.read(tmp_path, A)[0])) == {"m:d1|worker|0", "o:1"}
    assert set(player_space.read(tmp_path, A, "staged")["payload"]["worksites"]) == {"d2"}


# Moving the browsers in
def load(root, name, value, **options):
    report, view, _tag = cs.import_record(root, A, name, value if isinstance(value, str) else json.dumps(value), **options)
    return report, listed(view)


def test_a_record_is_archived_exactly_and_the_same_one_twice_adds_nothing(tmp_path, clock):
    raw = json.dumps({"drafts": [{"id": "x", **order()}], "goals": [{"id": "g", **order()}]}, indent=3)
    report, view = load(tmp_path, "order-plans", raw)
    assert report["added"] == 2 and set(view) == {"o:x", "g:g"}
    run(tmp_path, step("remove", "o:x", view["o:x"]["version"]))
    again, view = load(tmp_path, "order-plans", raw)
    assert again == report and set(view) == {"g:g"}
    archive = list((tmp_path / "player-space" / A / "browser-archive").glob("*.json"))
    assert len(archive) == 1 and json.loads(archive[0].read_text())["raw"] == raw


def test_an_old_browser_with_slightly_different_text_does_not_bring_a_signed_order_back(tmp_path, clock):
    _report, view = load(tmp_path, "order-plans", {"drafts": [{"id": "x", **order()}]})
    run(tmp_path, step("remove", "o:x", view["o:x"]["version"], why="done"))
    clock["t"] += 28 * 86400
    report, view = load(tmp_path, "order-plans", {"drafts": [{"id": "x", **order()}], "last": {"d1": 1}})
    assert report["finished"] == 1 and not view


def test_the_same_order_from_a_second_browser_waits_for_an_answer_but_two_in_one_browser_are_two(tmp_path, clock):
    report, view = load(tmp_path, "order-plans", {"drafts": [{"id": "x", **order()}, {"id": "y", **order()}]})
    assert report["double"] == 0
    report, view = load(tmp_path, "order-plans", {"drafts": [{"id": "z", **order()}]})
    assert report["double"] == 1 and view["o:z"]["hold"] == "double" and "hold" not in view["o:x"]
    kept = listed(run(tmp_path, step("keep", "o:z", view["o:z"]["version"])))
    assert "hold" not in kept["o:z"]


def test_an_order_without_an_answer_keeps_its_mark_and_a_sent_one_is_over(tmp_path, clock):
    _report, view = load(tmp_path, "order-plans", {"drafts": [{"id": "x", **order(), "submission": {"operations": []}}, {"id": "y", **order(), "submission": {"txId": "a" * 40}},
                                                             {"id": "z", **order(), "unanswered": True}]})
    assert set(view) == {"o:x", "o:z"} and all(item["data"]["unanswered"] is True for item in view.values())


@pytest.mark.parametrize("combine", ["broken", 7, [], None])
def test_a_broken_upgrade_plan_never_stops_the_others(tmp_path, clock, combine):
    _report, view = load(tmp_path, "stage-plan", {"plans": {"d1|worker|0": move()}, "chains": {"cc-1": {"state": "combine_signed", "combine": combine}}})
    assert "m:d1|worker|0" in view


def test_the_newer_version_of_one_slot_is_taken_and_a_card_keeps_one_place(tmp_path, clock):
    load(tmp_path, "stage-plan", {"plans": {"d1|worker|0": move(created_at="2026-12-05T00:00:00Z"), "d1|worker|1": move(slot=1, card="c2")}})
    _r, view = load(tmp_path, "stage-plan", {"plans": {"d1|worker|0": move(card="old", created_at="2026-12-04T00:00:00Z"), "d2|worker|0": move("d2", card="c2", created_at="2026-12-06T00:00:00Z")}})
    assert view["m:d1|worker|0"]["data"]["asset_ref"] == "c1"
    assert "m:d1|worker|1" not in view and view["m:d2|worker|0"]["data"]["asset_ref"] == "c2"


def test_what_was_on_atlas_before_and_is_missing_now_was_finished_elsewhere(tmp_path, clock):
    report, view = load(tmp_path, "stage-plan", {"plans": {"d1|worker|0": move()}}, synced=True)
    assert report["finished"] == 1 and not view
    _r, view = load(tmp_path, "stage-plan", {"plans": {"d1|worker|0": move(), "d1|worker|1": move(slot=1, card="c2")}, "removed": {"d1|worker|0": "2026-12-03T00:00:00Z"}})
    assert set(view) == {"m:d1|worker|1"}


def test_a_browser_clock_in_the_future_does_not_win_by_that(tmp_path, clock):
    load(tmp_path, "stage-plan", {"plans": {"d1|worker|0": move(created_at="2099-01-01T00:00:00Z")}})
    clock["t"] += 10
    now = listed(cs.read(tmp_path, A)[0])["m:d1|worker|0"]
    assert now["created_at"] == clock["t"] - 10


@pytest.mark.parametrize("name", ["stage-plan", "order-plans", "plot-lock", "planned-restake"])
@pytest.mark.parametrize("raw", ["{broken", "[1,2", "null", '"text"', "[[]]", '{"plans": 3, "drafts": 4, "x": 5}'])
def test_an_unreadable_record_is_archived_and_never_stops_the_move(tmp_path, clock, name, raw):
    _report, view = load(tmp_path, name, raw)
    assert not view and len(list((tmp_path / "player-space" / A / "browser-archive").glob("*.json"))) == 1


def test_locks_restakes_and_an_open_pool_deposit_move_too(tmp_path, clock):
    load(tmp_path, "plot-lock", [{"deed_uid": "I-1-A", "action": "lock", "baselineDays": None, "blockedReason": "x"}])
    load(tmp_path, "planned-restake", {"a": {"target_deed_uid": "d9", "slot_index": 2, "asset_ref": "c9", "saved_at": "2026-12-01T00:00:00Z"}})
    tx = "a" * 40
    _r, view = load(tmp_path, "pool:WOOD", {"rest": 3, "dec": 4, "tx_id": tx})
    assert set(view) == {"l:I-1-A", "m:d9|worker|2", f"p:WOOD|{tx}"} and "blockedReason" not in view["l:I-1-A"]["data"]
    report, view = load(tmp_path, "pool:WOOD", {"rest": 3, "dec": 4, "tx_id": "b" * 40})   # one open deposit per resource; the other stays in the archive
    assert report["older"] == 1 and f"p:WOOD|{'b' * 40}" not in view


def test_an_upgrade_plan_that_hung_in_the_wallet_is_ready_again(tmp_path, clock):
    plan = {"version": 2, "state": "combine_signed", "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z", "inputs": [], "origin": {}, "card": {}, "expected": {},
            "combine": {"nonce": "n1", "operation": ["custom_json", {}]}}
    _r, view = load(tmp_path, "stage-plan", {"chains": {"cc-1": plan}})
    assert view["c:cc-1"]["data"]["state"] == "ready" and view["c:cc-1"]["data"]["cleared_combine_nonce"] == "n1"


def test_an_old_record_never_replaces_a_later_edit_on_atlas(tmp_path, clock):
    clock["t"] = cs._when("2026-12-01T10:00:00Z")
    first = listed(run(tmp_path, step("set", "m:d1|worker|0", data=move(card="ten"))))["m:d1|worker|0"]
    clock["t"] = cs._when("2026-12-01T12:00:00Z")
    run(tmp_path, step("set", "m:d1|worker|0", version=first["version"], data=move(card="twelve")))
    clock["t"] = cs._when("2026-12-02T00:00:00Z")
    old = {**move(card="eleven"), "created_at": "2026-12-01T11:00:00Z"}
    assert load(tmp_path, "stage-plan", {"version": 1, "plans": {"d1|worker|0": old}})[0]["older"] == 1
    assert listed(cs.read(tmp_path, A)[0])["m:d1|worker|0"]["data"]["asset_ref"] == "twelve"


def test_of_two_old_browsers_the_later_edit_wins_in_either_order(tmp_path, clock):
    clock["t"] = cs._when("2026-12-02T00:00:00Z")
    early, late = ({**move(card=card), "created_at": f"2026-12-01T{hour}:00:00Z"} for card, hour in (("early", "10"), ("late", "12")))
    for root, records in ((tmp_path / "a", (early, late)), (tmp_path / "b", (late, early))):
        for data in records:
            load(root, "stage-plan", {"version": 1, "plans": {"d1|worker|0": data}})
        assert listed(cs.read(root, A)[0])["m:d1|worker|0"]["data"]["asset_ref"] == "late"


def test_what_the_privacy_page_says_about_the_records_is_what_happens(tmp_path, clock):
    """The log ends after 30 days and the note after a year, also for a player who never changes anything again. Staged changes stay."""
    from pathlib import Path
    from ceres import signing_rights
    page = (Path(cs.__file__).parent / "static" / "privacy.html").read_text()
    assert "Removed and signed changes: 30 days." in page and cs.LOG_KEEP_S == 30 * 86400
    assert "cannot come back: one year." in page and cs.GONE_KEEP_S == 365 * 86400
    assert "last 1,000 signings" in page and signing_rights.DONE_KEEP == 1000
    assert "up to ten older versions" in page and player_space.HISTORY_KEEP == 10
    assert "kept in this browser" not in page
    view = listed(run(tmp_path, step("set", "o:1", data=order()), step("set", "o:2", data=order())))
    run(tmp_path, step("remove", "o:1", view["o:1"]["version"]))
    folder, start = tmp_path / "player-space" / A, clock["t"]
    (tmp_path / "player-space" / "not an account").mkdir()
    (tmp_path / "player-space" / "not an account" / "changes.json").write_text("{broken")
    rows = lambda: json.loads((folder / "changes-log.json").read_text())["rows"]  # noqa: E731
    gone = lambda: json.loads((folder / "changes.json").read_text())["payload"]["gone"]  # noqa: E731
    clock["t"] = start + 29 * 86400
    assert cs.forget_old(tmp_path) == 0 and len(rows()) == 1
    clock["t"] = start + 31 * 86400
    assert cs.forget_old(tmp_path) == 1 and rows() == [] and set(gone()) == {"o:1"}
    refused(tmp_path, "removed", step("set", "o:1", data=order()))
    clock["t"] = start + 366 * 86400
    assert cs.forget_old(tmp_path) == 1 and gone() == {}
    assert set(listed(cs.read(tmp_path, A)[0])) == {"o:2"}
    assert cs.forget_old(tmp_path) == 0
