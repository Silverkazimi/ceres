"""The one home of an account's staged changes (maintainer, 28 Dec 2026; library/plans/online-profile-2026-12-28.md, sections 2, 3 and 6).

Every staged change is one entry of the `changes` document in the account's player space, changed only by small operations under the account lock
(`PATCH /api/me/changes`), as the routing setup is. The browser keeps no staged change of its own. A change that a device is signing right now is
held by `signing_rights`; this module asks it before it edits or removes anything.

- `set {id, version, data}`: creates the change (`version` 0) or replaces its content. The version must be the one the page saw (409 `stale`).
- `remove {id, version, why}`: removes it and remembers the id. Removing a removed change changes nothing.
- `keep {id, version}`: the player's answer to "Also staged on another device": this one is meant too.

Versions come from ONE counter of the document, so a slot that is staged again never gets a version it had before: (id, version) names one content for ever.
A batch is all-or-nothing, and an `op_id` seen before changes nothing.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import player_space

log = logging.getLogger("ceres.changes_store")
SCHEMA = 1
MAX_OPS = 500
MAX_CHANGES = 5000
MAX_CHANGE_BYTES = 256 * 1024
MAX_IMPORT_BYTES = 2 * 1024 * 1024
OPS_SEEN_KEEP = 2000
GONE_KEEP_S = 365 * 86400
GONE_KEEP = 20000
LOG_KEEP_S = 30 * 86400
# m: card or item move (one slot) · b: worksite build or building upgrade (one plot) · l: deed lock (one plot) · c: upgrade plan · o: work order ·
# g: material plan · p: the open second half of a pool deposit (resource|transaction of the sale; one open per resource)
KINDS = {"m": "move", "b": "build", "l": "lock", "c": "chain", "o": "order", "g": "goal", "p": "pool"}
RANDOM_KINDS = ("chain", "order", "goal", "pool")   # their id is never used twice, so a removed one never returns; the others name a place
ID = re.compile(r"[mblcogp]:[^\x00-\x1f<>\"]{1,200}\Z")
OP_ID = re.compile(r"[A-Za-z0-9:_|.\-]{1,80}\Z")
CHAIN_RANK = {"planned": 0, "cooling": 1, "ready": 2, "combine_signed": 3, "combined": 4, "done": 5, "cancelled": 6}


def _now() -> float:
    """The one clock of this module and of `signing_rights` (a test freezes it here)."""
    return time.time()


class ChangeRefusal(Exception):
    """One refused request: nothing of it was stored."""

    def __init__(self, message: str, status: int = 422, code: str = "invalid", *, op_index: int | None = None, change_id: str | None = None):
        super().__init__(message)
        self.status, self.code, self.op_index, self.change_id = status, code, op_index, change_id
        self.current: dict | None = None
        self.tag: str | None = None


def kind_of(change_id: str) -> str:
    return KINDS[change_id[0]]


def _when(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) / 1000 if value > 1e11 else float(value)
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def check_data(change_id: Any, data: Any) -> None:
    """The content belongs to its id and has the shape the page can draw. Game facts are never trusted from here: every signing reads them again."""
    if not isinstance(change_id, str) or not ID.fullmatch(change_id):
        raise ChangeRefusal("a change needs a valid id")
    if not isinstance(data, dict):
        raise ChangeRefusal("a change needs its content", change_id=change_id)
    try:
        size = len(json.dumps(data, allow_nan=False))
    except (ValueError, RecursionError):
        raise ChangeRefusal("the content of a change is not plain data", change_id=change_id) from None
    if size > MAX_CHANGE_BYTES or player_space._depth(data) > player_space.MAX_DEPTH - 3:
        raise ChangeRefusal("the change is too large", 413, change_id=change_id)
    kind, key = kind_of(change_id), change_id[2:]

    def bad(text: str):
        raise ChangeRefusal(text, change_id=change_id)
    if kind == "move":
        if data.get("action") not in ("stake", "unstake", "replace") or key != f"{data.get('deed_uid')}|{data.get('group_id')}|{data.get('slot_index')}":
            bad("a card move does not match its slot")
        if data["action"] != "unstake" and not data.get("asset_ref"):
            bad("a card move needs its card or item")
    elif kind == "build":
        if data.get("deed_uid") != key or not isinstance(data.get("target"), str) or not data["target"]:
            bad("a build does not match its plot")
    elif kind == "lock":
        if data.get("deed_uid") != key or data.get("action") not in ("lock", "unlock"):
            bad("a deed lock does not match its plot")
    elif kind == "chain":
        try:
            player_space.validate_payload("staged", {"chains": {key: data}})
        except player_space.SpaceError as exc:
            bad(str(exc))
    elif kind in ("order", "goal"):
        if not isinstance(data.get("deedUid"), str) or not data["deedUid"] or not isinstance(data.get("body"), dict):
            bad("an order needs its building and its terms")
    elif not re.fullmatch(r"[A-Z]{2,12}\|[0-9a-f]{40}", key) or key[-40:] != data.get("tx_id") or not (_positive(data.get("rest")) and _positive(data.get("dec"))):
        bad("an open pool deposit needs its resource and both amounts")


def _positive(value: Any) -> bool:
    try:
        return 0 < float(value) < 1e15
    except (TypeError, ValueError):
        return False


def _empty() -> dict:
    return {"schema": SCHEMA, "seq": 0, "changes": {}, "gone": {}, "ops_seen": [], "imports": {}}


def _put(payload: dict, change_id: str, data: dict, at: float, *, hold: str | None = None, source: str | None = None) -> dict:
    known = payload["changes"].get(change_id)
    payload["seq"] += 1
    entry = {"id": change_id, "kind": kind_of(change_id), "version": payload["seq"], "created_at": known["created_at"] if known else at,
             "updated_at": at, "data": data}
    if hold:
        entry["hold"] = hold
    if source:
        entry["source"] = source
    payload["changes"][change_id] = entry
    return entry


def take_out(payload: dict, change_id: str, why: str, at: float, *, tx_id: str | None = None) -> dict | None:
    entry = payload["changes"].pop(change_id, None)
    if entry is not None:
        # A signed order keeps what it was: an equal one from an old browser record may be that same order (`_merge_orders`).
        same = {"order": _canonical([entry["data"].get("deedUid"), entry["data"].get("body")]), "source": entry.get("source")} if entry["kind"] == "order" and why == "signed" else {}
        payload["gone"][change_id] = {"at": at, "why": why, "version": entry["version"], **({"tx_id": tx_id} if tx_id else {}), **same}
    return entry


def _check_places(payload: dict, touched: frozenset[str] = frozenset()) -> None:
    """One place per card: the ids already allow one change per slot, one build and one lock per plot. The refusal names the change of this batch
    (`touched`), not the one that was there: the page drops that one only and sends the others again."""
    places: dict[str, str] = {}
    pools: dict[str, str] = {}
    for change_id, entry in payload["changes"].items():
        if entry["kind"] == "pool" and (other := pools.setdefault(change_id.split("|")[0], change_id)) != change_id:
            raise ChangeRefusal("this resource already has an open pool deposit", 409, "place_taken", change_id=change_id if change_id in touched else other)
        if entry["kind"] != "move" or entry["data"]["action"] == "unstake":
            continue
        ref = str(entry["data"]["asset_ref"])
        if ref in places:
            raise ChangeRefusal("this card or item is already staged on another plot or slot", 409, "card_used", change_id=change_id if change_id in touched else places[ref])
        places[ref] = change_id
    if len(payload["changes"]) > MAX_CHANGES:
        raise ChangeRefusal(f"at most {MAX_CHANGES} staged changes", 413)
    if sum(1 for entry in payload["changes"].values() if entry["kind"] == "chain" and entry["data"].get("tombstone") is not True) > 200:
        raise ChangeRefusal("at most 200 upgrade plans", 413)


def _trim(payload: dict, at: float) -> None:
    payload["ops_seen"] = payload["ops_seen"][-OPS_SEEN_KEEP:]
    gone = {key: item for key, item in payload["gone"].items() if at - item["at"] < GONE_KEEP_S}
    if len(gone) > GONE_KEEP:
        gone = dict(sorted(gone.items(), key=lambda item: item[1]["at"])[-GONE_KEEP:])
    payload["gone"] = gone


# The document on disk. Everything below runs under player_space.locked(account).
def load(folder: Path, account: str) -> tuple[dict | None, dict]:
    """(document, payload to edit). The first time there is no `changes` document: it starts from the old `staged` one, which stays as an archive."""
    document = player_space._read_file(folder / "changes.json")
    if document is not None:
        payload = copy.deepcopy(document["payload"])
        if payload.pop("back_in_staged", None):   # an older version ran in between (tools/rollback_staged_changes.py): moves, builds and upgrade plans lived there
            old = player_space._read_file(folder / "staged.json") or {}
            _merge_stage_store(payload, old.get("payload") or {}, _now(), synced=False, held=frozenset(), source="atlas-staged")
        return document, payload
    payload = _empty()
    old = player_space._read_file(folder / "staged.json")
    if old is not None:
        at = _now()
        _merge_stage_store(payload, old["payload"] if isinstance(old.get("payload"), dict) else {}, at, synced=False, held=frozenset(), source="atlas-staged")
    return None, payload


def save(folder: Path, account: str, document: dict | None, payload: dict, at: float, removed: list[dict] = (), touched: frozenset[str] = frozenset()) -> dict:
    _check_places(payload, touched)
    _trim(payload, at)
    if len(json.dumps(payload, separators=(",", ":"))) > player_space.MAX_DOCUMENT_BYTES * 2:
        raise ChangeRefusal("there are too many staged changes to save another one", 413)
    if document is None:
        revision, generation = 1, secrets.token_hex(8)
    else:
        revision, generation = document["revision"] + 1, document["generation"]
        history = folder / "history" / "changes"
        history.mkdir(parents=True, exist_ok=True, mode=0o700)
        player_space._atomic_write(history / f"{document['revision']:08d}.json", document)
        for old in sorted(history.glob("*.json"))[:-player_space.HISTORY_KEEP]:
            old.unlink()
    if removed:
        _log(folder, removed, at)   # on disk BEFORE the change leaves the document
    fresh = {"schema_version": player_space.SCHEMA_VERSION, "account": account, "kind": "changes", "revision": revision, "generation": generation,
             "saved_at": int(at), "payload_sha256": hashlib.sha256(_canonical(payload).encode()).hexdigest(), "payload": payload}
    player_space._atomic_write(folder / "changes.json", fresh)
    return fresh


def _log(folder: Path, removed: list[dict], at: float) -> None:
    """Every change that left the list, for 30 days: what it was, when and why. For support; no page reads it."""
    path = folder / "changes-log.json"
    try:
        rows = player_space._read_file(path)
    except player_space.SpaceError:
        rows = None   # a broken log never stops a save
    kept = [row for row in (rows or {}).get("rows", []) if isinstance(row, dict) and at - row.get("at", 0) < LOG_KEEP_S][-4000:]
    player_space._atomic_write(path, {"revision": 1, "rows": kept + [{"at": at, **row} for row in removed]})


def forget_old(root: Path, *, now: float | None = None) -> int:
    """The daily sweep (retention.py): the 30 days of the log and the year of a done change also end for a player who changes nothing any more.
    Staged changes themselves never expire. Returns how many players something was forgotten for."""
    at, base, count = _now() if now is None else now, Path(root) / "player-space", 0
    for found in sorted(base.iterdir()) if base.is_dir() else ():
        if found.is_symlink() or not (found / "changes-log.json").exists() and not (found / "changes.json").exists():
            continue
        try:
            with player_space.locked(root, found.name) as folder:
                rows = (player_space._read_file(folder / "changes-log.json") or {}).get("rows", [])
                kept = [row for row in rows if isinstance(row, dict) and at - row.get("at", 0) < LOG_KEEP_S]
                if len(kept) < len(rows):
                    player_space._atomic_write(folder / "changes-log.json", {"revision": 1, "rows": kept})
                document = player_space._read_file(folder / "changes.json")
                over = document is not None and any(at - item["at"] >= GONE_KEEP_S for item in document["payload"]["gone"].values())
                if over:
                    document, payload = load(folder, found.name)
                    save(folder, found.name, document, payload, at)
                count += len(kept) < len(rows) or over
        except Exception:  # noqa: BLE001 -- one broken folder never stops the sweep for the others
            log.exception("old staged changes could not be swept for one player")
    return count


def etag(document: dict | None, rights: dict | None) -> str:
    return '"%s:%d:%d"' % (document["generation"] if document else "new", document["revision"] if document else 0, (rights or {}).get("revision", 0))


def view(document: dict | None, payload: dict, rights: dict | None) -> dict:
    """What a page gets: the changes, and who is signing which one. Never the remembered ids or another page's transaction content."""
    from . import signing_rights
    return {"schema": SCHEMA, "revision": document["revision"] if document else 0, "changes": list(payload["changes"].values()),
            "signing": signing_rights.shown(rights), "server_now": _now()}


# Requests
def read(root: Path, account: str) -> tuple[dict, str]:
    from . import signing_rights
    with player_space.locked(root, account) as folder:
        document, payload = load(folder, account)
        rights = signing_rights.current(folder, account)
        return view(document, payload, rights), etag(document, rights)


def _apply_one(payload: dict, op: dict, index: int, at: float, held: dict[tuple[str, int], str]) -> dict | None:
    kind, change_id, version = op.get("type"), op.get("id"), op.get("version")
    if kind not in ("set", "remove", "keep") or not isinstance(change_id, str) or not ID.fullmatch(change_id):
        raise ChangeRefusal("each step needs a type (set, remove or keep) and a change id", op_index=index)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise ChangeRefusal("each step names the version it saw", op_index=index, change_id=change_id)
    known = payload["changes"].get(change_id)
    signing = held.get((change_id, known["version"])) if known else None
    if kind == "remove":
        if known is None:
            return None
        if known["version"] != version:
            raise ChangeRefusal("this was changed on your other device", 409, "stale", op_index=index, change_id=change_id)
        if signing and signing not in ("paused", "overdue"):
            raise ChangeRefusal("this is being signed right now", 409, "signing", op_index=index, change_id=change_id)
        why = op.get("why") if op.get("why") in ("undone", "done") else "undone"
        entry = take_out(payload, change_id, why, at)
        return {"why": why, "change": entry}
    if known is not None and signing:
        raise ChangeRefusal("this is being signed right now", 409, "signing", op_index=index, change_id=change_id)
    if kind == "keep":
        if known is None or known["version"] != version:
            raise ChangeRefusal("this was changed on your other device", 409, "stale", op_index=index, change_id=change_id)
        _put(payload, change_id, known["data"], at)
        return None
    check_data(change_id, op.get("data"))
    if known is None and version != 0:
        raise ChangeRefusal("this was removed or signed on your other device", 409, "removed", op_index=index, change_id=change_id)
    if known is None and change_id in payload["gone"] and kind_of(change_id) in RANDOM_KINDS:
        raise ChangeRefusal("this was removed or signed on your other device", 409, "removed", op_index=index, change_id=change_id)
    if known is not None and known["version"] != version:
        raise ChangeRefusal("this was changed on your other device", 409, "stale", op_index=index, change_id=change_id)
    _put(payload, change_id, op["data"], at, hold=known.get("hold") if known else None)
    return None


def _gives_up_a_place(op: dict) -> bool:
    """A step that takes a saved card or pool deposit out of its place. Its new place is another step of the same batch."""
    return str(op.get("id"))[:1] in ("m", "p") and bool(op.get("version"))


def apply_ops(root: Path, account: str, ops: Any, *, leaving: bool = False) -> tuple[dict, str]:
    """One batch from a page. Returns what a read would; a refusal raises ChangeRefusal with that same view attached.
    `leaving`: the last save of a page that is gone, so nobody can send the rest again. A refused step is left out here instead, and then no saved place is
    given up either, or a card could lose its old place without getting the new one."""
    try:
        return _apply_batch(root, account, ops)
    except ChangeRefusal as refusal:
        first = refusal
    while leaving and first.change_id is not None:
        rest = [op for op in ops if op.get("id") != first.change_id and not _gives_up_a_place(op)]
        if not rest or len(rest) == len(ops):
            break
        ops = rest
        try:
            return _apply_batch(root, account, ops)
        except ChangeRefusal as refusal:
            first = refusal
    raise first


def _apply_batch(root: Path, account: str, ops: Any) -> tuple[dict, str]:
    from . import signing_rights
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS or any(not isinstance(op, dict) for op in ops):
        raise ChangeRefusal(f"send 1 to {MAX_OPS} steps")
    ids = [op.get("op_id") for op in ops]
    if any(not isinstance(item, str) or not OP_ID.fullmatch(item) for item in ids) or len(set(ids)) != len(ids):
        raise ChangeRefusal("each step needs its own op_id")
    with player_space.locked(root, account) as folder:
        document, payload = load(folder, account)
        rights = signing_rights.current(folder, account)
        before, tag = view(document, payload, rights), etag(document, rights)
        seen = set(payload["ops_seen"])
        fresh = [(index, op) for index, op in enumerate(ops) if op["op_id"] not in seen]
        if not fresh:
            return before, tag
        at, removed = _now(), []
        held = signing_rights.held(rights)
        try:
            for index, op in fresh:
                gone = _apply_one(payload, op, index, at, held)
                if gone:
                    removed.append(gone)
            payload["ops_seen"] += [op["op_id"] for _index, op in fresh]
            document = save(folder, account, document, payload, at, removed, frozenset(op["id"] for _index, op in fresh))
        except ChangeRefusal as refusal:
            refusal.current, refusal.tag = before, tag
            raise
        return view(document, payload, rights), etag(document, rights)


# Moving an old record in (section 6)
def _is_gone(payload: dict, change_id: str, made_at: float) -> bool:
    gone = payload["gone"].get(change_id)
    return gone is not None and (kind_of(change_id) in RANDOM_KINDS or gone["at"] >= made_at)


def _offer(payload: dict, change_id: str, data: Any, made_at: float, at: float, *, synced: bool, held, source: str, report: dict) -> None:
    """One old change. A place that is taken keeps the newer version; nothing that is being signed, or was removed since, is touched."""
    made_at = min(made_at, at)   # a browser clock that runs ahead never wins by that
    try:
        check_data(change_id, data)
    except ChangeRefusal:
        report["unreadable"] += 1
        return
    known = payload["changes"].get(change_id)
    if known is None:
        if synced or _is_gone(payload, change_id, made_at):
            report["finished"] += 1
            return
    else:
        if (change_id, known["version"]) in held or _canonical(known["data"]) == _canonical(data):
            report["same"] += 1
            return
        if kind_of(change_id) in ("order", "goal") or not _newer(known, data, made_at):
            report["older"] += 1
            return
    if change_id[0] == "p" and any(other_id != change_id and other_id.split("|")[0] == change_id.split("|")[0] for other_id in payload["changes"]):
        report["older"] += 1
        return
    if change_id[0] == "m" and data["action"] != "unstake":
        for other_id, other in list(payload["changes"].items()):
            if other_id != change_id and other["kind"] == "move" and other["data"]["action"] != "unstake" and str(other["data"]["asset_ref"]) == str(data["asset_ref"]):
                if (other_id, other["version"]) in held or other["updated_at"] >= made_at:
                    report["older"] += 1
                    return
                take_out(payload, other_id, "replaced", at)
    entry = _put(payload, change_id, data, at, source=source)
    entry["created_at"] = entry["updated_at"] = made_at or at   # of two old browsers the later edit wins, not the later move
    report["added"] += 1


def _newer(known: dict, data: dict, made_at: float) -> bool:
    if known["kind"] == "chain":
        mine, theirs = CHAIN_RANK.get(known["data"].get("state"), 0), CHAIN_RANK.get(data.get("state"), 0)
        if known["data"].get("combine") and mine >= CHAIN_RANK["combine_signed"] and mine < CHAIN_RANK["done"]:
            return theirs > mine and isinstance(data.get("combine"), dict) and data["combine"].get("nonce") == known["data"]["combine"].get("nonce")
        return theirs > mine or (theirs == mine and _when(data.get("updated_at")) > _when(known["data"].get("updated_at")))
    return made_at > known["updated_at"]


def _settled(prefix: str, data: Any) -> Any:
    """An old record without the transaction that hung in it: the rule of refresh-reset.js, "a refresh cancels everything that hangs"."""
    if not isinstance(data, dict):
        return data
    if prefix == "b":
        return {key: value for key, value in data.items() if key not in ("txId", "confirmed", "pendingAccount", "pendingOperations", "attemptUpdatedAt")}
    if prefix == "c" and data.get("state") == "combine_signed":
        return {**{key: value for key, value in data.items() if key != "problem"}, "state": "ready", "combine": None,
                "cleared_combine_nonce": data["combine"].get("nonce") if isinstance(data.get("combine"), dict) else None}
    return data


def _merge_stage_store(payload: dict, store: dict, at: float, *, synced: bool, held, source: str) -> dict:
    report = _report()
    removed = store.get("removed") if isinstance(store.get("removed"), dict) else {}
    parts = [(prefix, store.get(field)) for prefix, field in (("m", "plans"), ("b", "worksites"), ("c", "chains"))]
    for prefix, items in parts:
        for key, data in (items.items() if isinstance(items, dict) else ()):
            made = _when((data or {}).get("created_at")) if isinstance(data, dict) else 0.0
            data = _settled(prefix, data)
            mark = removed.get(f"w:{key}" if prefix == "b" else key)
            if prefix != "c" and mark is not None and _when(mark) >= made:
                report["finished"] += 1
                continue
            _offer(payload, f"{prefix}:{key}", data, made, at, synced=synced, held=held, source=source, report=report)
    for key, mark in removed.items():
        change_id = f"b:{key[2:]}" if str(key).startswith("w:") else f"m:{key}"
        moment, known = min(_when(mark), at), payload["changes"].get(change_id)
        if not ID.fullmatch(change_id) or known and ((change_id, known["version"]) in held or known["updated_at"] > moment):
            continue
        if known:
            take_out(payload, change_id, "undone", moment)
        elif payload["gone"].get(change_id, {}).get("at", 0) < moment:
            payload["gone"][change_id] = {"at": moment, "why": "undone", "version": 0}
    return report


def _report() -> dict:
    return {"added": 0, "same": 0, "older": 0, "finished": 0, "double": 0, "unreadable": 0}


def _merge_orders(payload: dict, store: dict, at: float, *, source: str, held) -> dict:
    """Orders have no natural identity: the same order from two browsers may be one or two. The second one waits for the player's answer."""
    report = _report()
    others = {_canonical([entry["data"]["deedUid"], entry["data"]["body"]]) for entry in payload["changes"].values()
              if entry["kind"] == "order" and entry.get("source") != source}
    others |= {gone["order"] for gone in payload["gone"].values() if gone.get("order") and gone.get("source") != source}
    for prefix, field in (("g", "goals"), ("o", "drafts")):
        for item in store.get(field) if isinstance(store.get(field), list) else ():
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                report["unreadable"] += 1
                continue
            submission = item.get("submission")
            if prefix == "o" and isinstance(submission, dict) and submission.get("txId"):
                report["finished"] += 1   # it was sent: a refresh takes it out of Changes too
                continue
            data = {key: value for key, value in item.items() if key not in ("id", "submission")}
            if submission:
                data["unanswered"] = True
            change_id, before = f"{prefix}:{item['id']}", report["added"]
            _offer(payload, change_id, data, _when(item.get("created_at")) or at, at, synced=False, held=held, source=source, report=report)
            if prefix == "o" and report["added"] > before and _canonical([data["deedUid"], data["body"]]) in others:
                payload["changes"][change_id]["hold"] = "double"
                report["double"] += 1
    return report


def import_record(root: Path, account: str, name: Any, raw: Any, *, synced: bool = False) -> tuple[dict, dict, str]:
    """One old browser record, exactly as it was stored: archived first (never cleaned up), then its changes are added. The same record twice adds nothing.
    `name` is the browser key without the account; returns (report, view, etag)."""
    from . import signing_rights
    if name not in ("stage-plan", "order-plans", "plot-lock", "planned-restake", "archive") and not re.fullmatch(r"pool:[A-Z]{2,12}", str(name)):
        raise ChangeRefusal("unknown record")
    if not isinstance(raw, str) or len(raw.encode("utf-8", "surrogatepass")) > MAX_IMPORT_BYTES:
        raise ChangeRefusal("the record is missing or too large", 413)
    digest = hashlib.sha256(f"{name}\n{raw}".encode("utf-8", "surrogatepass")).hexdigest()
    with player_space.locked(root, account) as folder:
        document, payload = load(folder, account)
        rights = signing_rights.current(folder, account)
        if digest in payload["imports"]:
            return payload["imports"][digest]["report"], view(document, payload, rights), etag(document, rights)
        at = _now()
        archive = folder / "browser-archive"
        archive.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = archive / f"{digest}.json"
        if not path.exists():
            player_space._atomic_write(path, {"revision": 1, "name": name, "at": at, "synced": synced, "raw": raw})
        held, source, report = signing_rights.held(rights), f"browser:{digest[:12]}", _report()
        try:
            store = json.loads(raw) if name != "archive" else None
        except (ValueError, RecursionError):
            store, report["unreadable"] = None, 1
        if name == "stage-plan" and isinstance(store, dict):
            report = _merge_stage_store(payload, store, at, synced=synced, held=held, source=source)
        elif name == "order-plans" and isinstance(store, dict):
            report = _merge_orders(payload, store, at, source=source, held=held)
        elif name == "plot-lock" and isinstance(store, list):
            for item in store:
                if not isinstance(item, dict) or item.get("txId"):
                    report["finished" if isinstance(item, dict) else "unreadable"] += 1
                    continue
                data = {key: value for key, value in item.items() if key not in ("blockedReason", "operations", "signedAt", "actionId", "accepted", "notFound")}
                _offer(payload, f"l:{item.get('deed_uid')}", data, at, at, synced=False, held=held, source=source, report=report)
        elif name == "planned-restake" and isinstance(store, dict):
            for item in store.values():
                if not isinstance(item, dict):
                    report["unreadable"] += 1
                    continue
                deed, group, slot = item.get("target_deed_uid"), item.get("group_id") or "worker", item.get("slot_index")
                data = {"deed_uid": deed, "group_id": group, "slot_index": slot, "action": "stake", "asset_ref": item.get("asset_ref"), "evict_asset_ref": None,
                        "source_deed_uid": item.get("source_deed_uid"), "name": item.get("name"), "asset": None, "previous_asset": None, "origin": "restake",
                        "unstake_tx": item.get("unstake_tx"), "created_at": item.get("saved_at")}
                _offer(payload, f"m:{deed}|{group}|{slot}", data, _when(item.get("saved_at")), at, synced=False, held=held, source=source, report=report)
        elif str(name).startswith("pool:") and isinstance(store, dict):
            _offer(payload, f"p:{name[5:]}|{store.get('tx_id')}", store, _when(store.get("at")) or at, at, synced=False, held=held, source=source, report=report)
        elif name != "archive" and store is not None:
            report["unreadable"] += 1
        payload["imports"][digest] = {"name": name, "at": at, "report": report}
        document = save(folder, account, document, payload, at)
        return report, view(document, payload, rights), etag(document, rights)
