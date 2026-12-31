"""Who may sign which staged change right now: handed out once (library/plans/online-profile-2026-12-28.md, sections 4 and 5).

A placed work order cannot be cancelled, so two tabs or two devices must never sign the same staged change. The rights live in their own file
(`signing.json`), beside the changes and under the same account lock; no page can write that file except through the calls below, and every answer is on disk
before it leaves. One right covers ONE transaction and the changes in it.

A right's `state`:
- `open`     the wallet is being asked.
- `sending`  only a wallet that just signs (Keychain on a computer): the page asked, with the transaction id, and may send it now.
- `paused`   only a wallet that sends by itself (the phone): its page is gone and the request may still be approved.

What ends a right, besides the page's own report:
- `open`, wallet signs: no sign of life for LOST_AFTER_S. Safe, because the page must ask again (`send`) before it sends, and is refused then.
- `sending`: Hive has the transaction, or says that it expired and never arrived (`hive_rpc.known_transaction_status`). Hive forgets that after a while;
  then the account's own history decides, as for `paused`. An hour after it expired it is shown as `overdue`, and the player may remove the change.
- `paused`: the operation is in the account's own history, or that history proves that it never arrived (`routes_confirm.prove_own_action`).
A Hive read that fails, or says anything else, never ends a right.

The page's own "not sent" ends a right only while nothing can have left. Once a right is `sending` it does not: another tab may have marked the saved
transaction as cancelled in the very moment it went out. Then Hive decides. "Refused" (it is on Hive and the game said no) always ends it.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import changes_store, player_space
from .changes_store import ChangeRefusal

LOST_AFTER_S = 120          # the page reports every 20 s; a hidden tab may run its timers only once a minute
SEND_LIFETIME_S = 3600      # Hive's longest transaction lifetime: a later expiration is not a real one
OVERDUE_S = 3600
LOOK_EVERY_S = 60
LOOK_CLAIM_S = 90           # one look at Hive at a time
DONE_KEEP = 1000
MAX_RIGHTS = 200
TAKEN = "This change is being signed somewhere else. Nothing was sent."
RIGHT_ID = re.compile(r"[A-Za-z0-9\-]{16,64}\Z")
TX_ID = re.compile(r"[0-9a-f]{40}\Z")


def _now() -> float:
    return changes_store._now()


def _load(folder: Path) -> dict:
    stored = player_space._read_file(folder / "signing.json")
    return stored if stored is not None else {"revision": 0, "rights": {}, "done": {}}


def _save(folder: Path, rights: dict) -> None:
    rights["revision"] += 1
    if len(rights["done"]) > DONE_KEEP:
        rights["done"] = dict(sorted(rights["done"].items(), key=lambda item: item[1]["at"])[-DONE_KEEP:])
    player_space._atomic_write(folder / "signing.json", rights)


def _end(rights: dict, right_id: str, outcome: str, at: float) -> dict:
    right = rights["rights"].pop(right_id)
    rights["done"][right_id] = {"outcome": outcome, "at": at, "page": right["page"], "items": right["items"], "final": right["final"],
                                "digest": right["digest"], "tx_id": right.get("tx_id")}
    return right


def _lost(right: dict, at: float) -> bool:
    return bool(right.get("gone")) or at - right["beat"] > LOST_AFTER_S


def current(folder: Path, account: str) -> dict:
    """The rights after everything that time alone decides. Under the account lock."""
    rights, at, changed = _load(folder), _now(), False
    for right_id, right in list(rights["rights"].items()):
        if right["state"] == "open" and _lost(right, at):
            if right["wallet"] == "signs":
                _end(rights, right_id, "freed", at)
            else:
                right.update(state="paused", paused_at=at)
            changed = True
    if changed:
        _save(folder, rights)
    return rights


def _state(right: dict) -> str:
    return "overdue" if right["state"] == "sending" and _now() > right["expires"] + OVERDUE_S else right["state"]


def held(rights: dict) -> dict[tuple[str, int], str]:
    """(change id, version) -> state, for every change somebody may be signing."""
    return {(item["id"], item["version"]): _state(right) for right in rights["rights"].values() for item in right["items"]}


def shown(rights: dict | None) -> list[dict]:
    """For the pages: which changes, which page, since when. Not the right's own id: whoever has that id can end the right."""
    return [{"items": right["items"], "page": right["page"], "state": _state(right), "since": right["begun"], "tx_id": right.get("tx_id"),
             "lost": _lost(right, _now())} for right in (rights or {}).get("rights", {}).values()]


def _items(value: Any) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= 200:
        raise ChangeRefusal("name the staged changes this transaction belongs to")
    out = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("version"), int) or isinstance(item["version"], bool):
            raise ChangeRefusal("each staged change needs its id and version")
        # `stays`: this transaction is only its first step (the unstake of a card that moves to another plot). It is held like the rest, and stays staged.
        out.append({"id": item["id"], "version": item["version"], **({"stays": True} if item.get("stays") is True else {})})
    if len({item["id"] for item in out}) != len(out):
        raise ChangeRefusal("a staged change is named twice")
    return out


def _check_operations(account: str, operations: Any) -> None:
    from .routes_confirm import find_exact_action
    try:
        if len(json.dumps(operations)) > 64 * 1024:
            raise ValueError
        find_exact_action([], account, operations)   # the shape Ceres can find again in the account's history: own operations with a nonce
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise ChangeRefusal("these operations cannot be signed from staged changes") from exc


def _digest(body: list) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _need_live(payload: dict, items: list[dict]) -> None:
    for item in items:
        change = payload["changes"].get(item["id"])
        if change is None:
            raise ChangeRefusal("this was removed or signed on your other device", 409, "removed", change_id=item["id"])
        if change["version"] != item["version"]:
            raise ChangeRefusal("this was changed on your other device", 409, "stale", change_id=item["id"])


def _ask(rights: dict, payload: dict, account: str, body: dict, at: float) -> dict:
    right_id, page, wallet = body.get("right"), body.get("page"), body.get("wallet")
    if not isinstance(right_id, str) or not RIGHT_ID.fullmatch(right_id) or not isinstance(page, str) or not RIGHT_ID.fullmatch(page) or wallet not in ("signs", "sends"):
        raise ChangeRefusal("invalid signing request")
    items = _items(body.get("items"))
    operations = body.get("operations")
    _check_operations(account, operations)
    digest = _digest([wallet, items, operations])
    known = rights["rights"].get(right_id)
    if known is not None:   # the answer to the first ask was lost
        if known["digest"] == digest and known["page"] == page and known["state"] == "open":
            return {"right": right_id, "state": "open"}
        raise ChangeRefusal("this signing was started before with other contents", 409, "taken_back")
    if right_id in rights["done"]:
        raise ChangeRefusal("this signing is over", 409, "taken_back")
    if len(rights["rights"]) >= MAX_RIGHTS:
        raise ChangeRefusal("too many signings are open", 409, "signing")
    _need_live(payload, items)
    for item in items:
        if payload["changes"][item["id"]].get("hold"):
            raise ChangeRefusal("choose Keep or Remove for this order first", 409, "needs_choice", change_id=item["id"])
    free = _earlier_steps(rights, page, operations)
    now_held = held({"rights": {other_id: other for other_id, other in rights["rights"].items() if other_id not in free}})
    for item in items:
        if any((item["id"], item["version"]) == (held_item["id"], held_item["version"]) and not (held_item.get("stays") and item["id"].startswith("m:"))
               for other_id in free for held_item in rights["rights"][other_id]["items"]):
            raise ChangeRefusal("this is being signed on your other device or tab", 409, "signing", change_id=item["id"])
        state = now_held.get((item["id"], item["version"]))
        if state:
            raise ChangeRefusal("this may still be approved on your phone" if state == "paused" else "this is being signed on your other device or tab",
                                409, "paused" if state == "paused" else "signing", change_id=item["id"])
    rights["rights"][right_id] = {"page": page, "wallet": wallet, "items": items, "operations": operations, "digest": digest,
                                  "final": body.get("final") is not False, "state": "open", "begun": at, "beat": at}
    return {"right": right_id, "state": "open"}


def _earlier_steps(rights: dict, page: str, operations: list) -> set[str]:
    """A card move can need two transactions: the unstake first, then the stake. The page that holds the first step (`stays`) may ask for the next one
    before the first is proven; nobody else may, and never for the same operations."""
    return {right_id for right_id, right in rights["rights"].items() if right["page"] == page and right["state"] in ("open", "sending")
            and right["operations"] != operations and any(item.get("stays") for item in right["items"])}


def _mine(rights: dict, body: dict) -> tuple[str, dict | None]:
    right_id = body.get("right")
    if not isinstance(right_id, str):
        raise ChangeRefusal("invalid signing request")
    right = rights["rights"].get(right_id)
    if (right or rights["done"].get(right_id, {})).get("page") != body.get("page"):
        raise ChangeRefusal("this signing is not known", 409, "taken_back")
    return right_id, right


def _send(rights: dict, payload: dict, body: dict, at: float) -> dict:
    right_id, right = _mine(rights, body)
    tx_id, expires = body.get("tx_id"), body.get("expires")
    if not isinstance(tx_id, str) or not TX_ID.fullmatch(tx_id) or isinstance(expires, bool) or not isinstance(expires, (int, float)) or not at - 60 < expires <= at + SEND_LIFETIME_S + 60:
        raise ChangeRefusal("a transaction needs its id and its expiration")
    if right is None or right["wallet"] != "signs" or right["state"] == "sending" and right["tx_id"] != tx_id:
        raise ChangeRefusal("the right to sign was taken back; nothing may be sent", 409, "taken_back")
    if right["state"] == "sending":
        return {"right": right_id, "state": "sending"}
    _need_live(payload, right["items"])
    right.update(state="sending", tx_id=tx_id, expires=expires, beat=at)
    return {"right": right_id, "state": "sending"}


def _close(payload: dict, right: dict, at: float, *, tx_id: str | None) -> list[dict]:
    """The transaction is on Hive. The changes in it are done, unless the player staged something new in their place."""
    removed = []
    for item in right["items"] if right["final"] else ():
        change = payload["changes"].get(item["id"])
        if not item.get("stays") and change is not None and change["version"] == item["version"]:
            removed.append({"why": "signed", "tx_id": tx_id, "change": changes_store.take_out(payload, item["id"], "signed", at, tx_id=tx_id)})
    return removed


def act(root: Path, account: str, body: Any) -> tuple[dict, dict, str]:
    """One signing call of a page: ask, beat, send, finish, leave or gone. Returns (answer, view of the changes, etag)."""
    if not isinstance(body, dict) or body.get("action") not in ("ask", "beat", "send", "finish", "leave", "gone"):
        raise ChangeRefusal("invalid signing request")
    action = body["action"]
    with player_space.locked(root, account) as folder:
        document, payload = changes_store.load(folder, account)
        rights, at, removed = current(folder, account), _now(), []
        before = json.dumps(rights, sort_keys=True)
        try:
            if action == "ask":
                answer = _ask(rights, payload, account, body, at)
            elif action == "send":
                answer = _send(rights, payload, body, at)
            elif action == "beat":
                right_id, right = _mine(rights, body)
                if right is None:
                    raise ChangeRefusal("the right to sign was taken back; nothing may be sent", 409, "taken_back")
                right.update(beat=at)
                right.pop("gone", None)
                if right["state"] == "paused":   # the page slept and is back; nobody else could take the change meanwhile
                    right["state"] = "open"
                answer = {"right": right_id, "state": right["state"]}
            elif action == "leave":
                # The page stopped waiting for a phone that may still approve. Only Hive can tell now.
                right_id, right = _mine(rights, body)
                if right is not None:
                    right.update(gone=True, look_at=0)
                answer = {"right": right_id, "state": "left"}
            elif action == "finish":
                outcome, tx_id = body.get("outcome"), body.get("tx_id")
                known = isinstance(body.get("right"), str) and (body["right"] in rights["rights"] or body["right"] in rights["done"])
                if outcome == "not_sent" and not known and all(isinstance(body.get(key), str) and RIGHT_ID.fullmatch(body[key]) for key in ("right", "page")):
                    # It overtook its own ask: that ask must not be given any more.
                    rights["done"][body["right"]] = {"outcome": outcome, "at": at, "page": body["page"], "items": [], "final": True, "digest": None, "tx_id": None}
                right_id, right = _mine(rights, body)
                if outcome not in ("placed", "refused", "not_sent") or tx_id is not None and (not isinstance(tx_id, str) or not TX_ID.fullmatch(tx_id)):
                    raise ChangeRefusal("invalid signing result")
                over = right or rights["done"][right_id]
                if outcome == "placed" and over.get("outcome") != "placed":
                    removed = _close(payload, over, at, tx_id=tx_id or over.get("tx_id"))
                if right is not None and outcome == "not_sent" and right["state"] == "sending":
                    right.update(gone=True, look_at=0)
                    answer = {"right": right_id, "state": "sending"}
                else:
                    if right is not None:
                        _end(rights, right_id, outcome, at)
                    elif outcome == "placed":
                        over["outcome"] = "placed"
                    answer = {"right": right_id, "state": "done"}
            else:
                page = body.get("page")
                if not isinstance(page, str) or not RIGHT_ID.fullmatch(page):
                    raise ChangeRefusal("invalid signing request")
                for right in rights["rights"].values():
                    if right["page"] == page:
                        right["gone"] = True
                answer = {"state": "gone"}
        except ChangeRefusal as refusal:
            refusal.current, refusal.tag = changes_store.view(document, payload, rights), changes_store.etag(document, rights)
            raise
        # The change leaves the list BEFORE its right ends: a crash in between leaves it held, never free to be signed again.
        if removed:
            document = changes_store.save(folder, account, document, payload, at, removed)
        if json.dumps(rights, sort_keys=True) != before:
            _save(folder, rights)
        if action in ("gone", "leave"):
            rights = current(folder, account)
        return answer, changes_store.view(document, payload, rights), changes_store.etag(document, rights)


# Looking on Hive after a page disappeared
def _due(right: dict, at: float) -> bool:
    if right.get("look_at", 0) > at:
        return False
    return right["state"] == "paused" or right["state"] == "sending" and _lost(right, at)


def _verdict(account: str, right: dict, *, history=None, transaction=None) -> dict:
    """One bounded read, outside the account lock: placed, not_sent or open. Any error is `open`."""
    try:
        if right["state"] == "sending":
            from .hive_rpc import known_transaction_status
            bound = datetime.fromtimestamp(right["expires"] + 1, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
            status, _block = (transaction or known_transaction_status)(right["tx_id"], bound)
            if status != "unknown" or _now() <= right["expires"] + OVERDUE_S:
                return {"placed": status == "included", "not_sent": status == "expired" and _now() > right["expires"], "tx_id": right["tx_id"]}
        from . import routes_confirm
        # The phone may have approved at the last moment its page was alive, so the clock starts there and not at the beginning.
        until = right["expires"] if right["state"] == "sending" else max(right["begun"], right["beat"]) + routes_confirm.EXPIRY_AFTER_S
        proof = routes_confirm.prove_own_action(account, right["operations"], earliest=right["begun"], until=until,
                                                history=history, scan=right.get("scan"), closed=_now() > until)
        return {"placed": proof["status"] == "found", "not_sent": proof["status"] == "absent", "tx_id": proof.get("tx_id"), "scan": proof.get("scan")}
    except Exception:   # noqa: BLE001 -- only proof ends a right; whatever went wrong here is not proof
        return {"placed": False, "not_sent": False, "tx_id": None}


def look(root: Path, account: str, *, history=None, transaction=None) -> tuple[dict, str]:
    """Look up at most two unclear signings on Hive, each at most once a minute. A page that shows one asks for this."""
    with player_space.locked(root, account) as folder:
        rights, at = current(folder, account), _now()
        due = [right_id for right_id, right in rights["rights"].items() if _due(right, at)][:2]
        for right_id in due:
            rights["rights"][right_id]["look_at"] = at + LOOK_CLAIM_S
        if due:
            _save(folder, rights)
        copies = {right_id: json.loads(json.dumps(rights["rights"][right_id])) for right_id in due}
    for right_id, right in copies.items():
        verdict = _verdict(account, right, history=history, transaction=transaction)
        with player_space.locked(root, account) as folder:
            rights, at = current(folder, account), _now()
            now = rights["rights"].get(right_id)
            if now is None:
                continue
            if verdict["placed"]:
                document, payload = changes_store.load(folder, account)
                removed = _close(payload, now, at, tx_id=verdict["tx_id"])
                if removed:
                    changes_store.save(folder, account, document, payload, at, removed)
                now["tx_id"] = verdict["tx_id"]
                _end(rights, right_id, "placed", at)
            elif verdict["not_sent"] and now["state"] == right["state"] and now["beat"] == right["beat"]:   # its page did not come back meanwhile
                _end(rights, right_id, "not_sent", at)
            else:
                now["look_at"] = at + LOOK_EVERY_S
                if verdict.get("scan"):
                    now["scan"] = verdict["scan"]
            _save(folder, rights)
    return changes_store.read(root, account)


def check_begin(root: Path, account: str, statement: Any, operations: list) -> str | None:
    """The fence at `/api/confirm/intent`: every start says which right it belongs to, or that it belongs to no staged change (`none`). A page from before
    this rule says neither, and is refused. Where this server is the account's home, the right must also exist and be about these operations."""
    if statement == "none":
        return None
    if not isinstance(statement, str) or not RIGHT_ID.fullmatch(statement):
        return "Ceres was updated. Reload this page before you sign. Nothing was sent."
    if root is None:
        return None
    with player_space.locked(root, account) as folder:
        right = current(folder, account)["rights"].get(statement)
    if right is None or right["state"] != "open" or json.dumps(right["operations"], sort_keys=True) != json.dumps(operations, sort_keys=True):
        return TAKEN
    return None
