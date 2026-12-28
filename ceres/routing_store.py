""": the one stored routing setup of an account, changed only by small operations (`PATCH /api/me/routing`).

Owner (): "There can always be just one routing for all. No local routing EVER!!! Just only stored routing." Rulings  (the server is the
only home) and  ("the production server always wins"). The document lives in the account's player space (`player_space`, kind "routing"); this module is the only
writer the routing screen uses. Every operation is applied under the account lock, so two devices never overwrite each other:

- `add {rule}`: refused with 409 `duplicate` (and the existing route's id) when a live route already has the same route key, or 409 `removed` for an id that
  was removed. Route key (, Front Door ruling 18 Nov): source region + resource + route kind + sold-for symbol, so selling the same resource for SPS
  and for DEC are two routes.
- `set {id, fields}`: changes named fields of one route. Within one field the save that reaches the server last wins; edits to different fields both apply.
  A change that would make a duplicate is refused (409 `duplicate`); a removed route is refused (409 `removed`).
- `remove {id}`: leaves a tombstone; removing a removed route changes nothing.
- `floor {value}`: sets the protected wallet DEC exactly (it can be lowered).

A batch is all-or-nothing. An `op_id` seen before (the last OPS_SEEN_KEEP) changes nothing, so a retry after a timeout never adds a route twice. Times are
the server's own. Every saved version is kept in `history/routing/` before it is replaced, the last HISTORY_KEEP of them (maintainer ruling 20 Dec 2026 and
working-agreement rule 23: ten prior setup versions).
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import secrets
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from . import harvest_routing as routing
from . import player_space, routing_plan

MAX_OPS = 50
OPS_SEEN_KEEP = 500
TOMBSTONES_KEEP = 5000
HISTORY_KEEP = 10
SCHEMA = 2
SETTABLE = ("quantity", "slippage", "symbol", "source_region", "route_kind")
RULE_FIELDS = {"id", "kind", "source_region", "symbol", "destination_symbol", "dec_source", "quantity_mode", "quantity", "slippage"}
ROUTE_KINDS = {"sale_dec": {"kind": "sell", "dec_source": None, "destination_symbol": "DEC"},
               "lp_wallet": {"kind": "liquidity", "dec_source": "wallet", "destination_symbol": None},
               "lp_sell_half": {"kind": "liquidity", "dec_source": "swap_half", "destination_symbol": None}}
ID_PATTERN = re.compile(r"^[A-Za-z0-9:_|.\-]{1,80}$")
REGION_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
SYMBOL_PATTERN = re.compile(r"^[A-Z]{2,12}$")
FLOOR_PATTERN = re.compile(r"^(?:0|[0-9]+(?:\.[0-9]+)?)$")
_log = logging.getLogger("ceres.routing")


def _now() -> float:
    """The one clock of this module (a test freezes it here)."""
    return time.time()


class StoreRefusal(Exception):
    """One refused operation: nothing of the batch was stored."""

    def __init__(self, message: str, status: int = 422, code: str = "invalid", op_index: int | None = None, existing_id: str | None = None):
        super().__init__(message)
        self.status, self.code, self.op_index, self.existing_id = status, code, op_index, existing_id
        self.current: dict | None = None


def route_kind_of(rule: dict) -> str:
    if rule.get("kind") == "liquidity":
        return "lp_wallet" if rule.get("dec_source") == "wallet" else "lp_sell_half"
    return "sell"


def route_key(rule: dict) -> str:
    """region | RESOURCE | kind | SOLD-FOR (empty for liquidity). The browser's routeKey (routing-setup.js) is the same function."""
    kind = route_kind_of(rule)
    target = "" if kind != "sell" else str(rule.get("destination_symbol") or "DEC").upper()   # a sale names DEC unless it says otherwise, as in the browser
    return f"{rule.get('source_region')}|{str(rule.get('symbol') or '').upper()}|{kind}|{target}"


def _is_rule(rule: Any) -> bool:
    return isinstance(rule, dict) and isinstance(rule.get("id"), str)


def _check_rule(rule: dict) -> None:
    """A route as it is about to be stored: refused with 422 when it is not a route the planner can price."""
    if not ID_PATTERN.fullmatch(str(rule.get("id", ""))):
        raise StoreRefusal("a route needs an id of at most 80 letters, digits or :_|.-")
    if not isinstance(rule.get("source_region"), str) or not REGION_PATTERN.fullmatch(rule["source_region"]):
        raise StoreRefusal("a route needs a source region")
    if not isinstance(rule.get("symbol"), str) or not SYMBOL_PATTERN.fullmatch(rule["symbol"]):
        raise StoreRefusal("a route needs a resource")
    try:
        routing_plan.rule_kind(rule)
    except routing.RoutingError as exc:
        raise StoreRefusal(str(exc)) from None
    if rule.get("quantity_mode") == "percent":
        raw = str(rule.get("quantity", ""))
        if not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= 100:
            raise StoreRefusal("a route percent must be a whole number from 1% to 100%")
    if rule.get("slippage") is not None:
        try:
            routing.validate_slippage(rule["slippage"])
        except routing.RoutingError as exc:
            raise StoreRefusal(str(exc)) from None


def _clean_new_rule(rule: Any) -> dict:
    if not isinstance(rule, dict) or set(rule) - RULE_FIELDS:
        raise StoreRefusal("a new route may only name: " + ", ".join(sorted(RULE_FIELDS)))
    out = {key: value for key, value in rule.items() if value is not None}
    out["quantity_mode"] = "percent"
    out["quantity"] = str(out.get("quantity", "")).replace(",", "").strip()
    out.setdefault("slippage", "2.5")
    if out.get("kind") == "sell":
        out.pop("dec_source", None)
    _check_rule(out)
    return out


def _apply_fields(rule: dict, fields: Any) -> dict:
    if not isinstance(fields, dict) or not fields or set(fields) - set(SETTABLE):
        raise StoreRefusal("a change may only set: " + ", ".join(SETTABLE))
    out = dict(rule)
    for field, value in fields.items():
        if field == "route_kind":
            if value not in ROUTE_KINDS:
                raise StoreRefusal("unknown route kind")
            for key, item in ROUTE_KINDS[value].items():
                if item is None:
                    out.pop(key, None)
                else:
                    out[key] = item
        elif field in {"quantity", "slippage"}:
            out[field] = str(value).replace(",", "").strip()
            if field == "quantity":
                out["quantity_mode"] = "percent"
        else:
            out[field] = value
    _check_rule(out)
    return out


def _live(payload: dict) -> list[dict]:
    dead = {tomb.get("id") for tomb in payload.get("deleted", []) if isinstance(tomb, dict)}
    return [rule for rule in payload.get("rules", []) if _is_rule(rule) and rule["id"] not in dead]


def _duplicate_of(payload: dict, rule: dict) -> str | None:
    key = route_key(rule)
    for other in _live(payload):
        if other["id"] != rule["id"] and route_key(other) == key:
            return other["id"]
    return None


def _dead(payload: dict) -> set[str]:
    return {tomb.get("id") for tomb in payload.get("deleted", []) if isinstance(tomb, dict)}


def merge_duplicates(payload: dict, at: float) -> list[dict]:
    """Two live routes with one route key (made before the server enforced it) become one: the first keeps its id and the summed percent, the second is
    removed. Merged only when both are whole percents with the same slippage and the sum is at most 100%; anything else is kept as it is and logged, so
    no money decision is ever changed silently. Returns what was merged."""
    merged, first_of = [], {}
    for rule in _live(payload):
        key = route_key(rule)
        if key not in first_of:
            first_of[key] = rule
            continue
        keep = first_of[key]
        same = (keep.get("quantity_mode") == rule.get("quantity_mode") == "percent"
                and str(keep.get("slippage", "2.5")) == str(rule.get("slippage", "2.5")))
        try:
            total = int(str(keep["quantity"])) + int(str(rule["quantity"]))
        except (KeyError, ValueError):
            total = 101
        if not same or total > 100:
            _log.warning("routing_duplicate_kept key_kind=%s reason=%s", route_kind_of(rule), "not-mergeable")
            continue
        keep["quantity"] = str(total)
        keep["updated_at"] = at
        payload["deleted"].append({"id": rule["id"], "at": at, "merged_into": keep["id"]})
        merged.append({"kept": keep["id"], "removed": rule["id"], "quantity": str(total)})
    if merged:
        payload["rules"] = [rule for rule in payload["rules"] if not (_is_rule(rule) and rule["id"] in {item["removed"] for item in merged})]
        _log.info("routing_duplicates_merged count=%d", len(merged))
    return merged


def _base_payload(current: dict | None) -> dict:
    payload = copy.deepcopy(current["payload"]) if current else {}
    payload["schema"] = SCHEMA
    payload["rules"] = list(payload["rules"]) if isinstance(payload.get("rules"), list) else []   # entries that are not routes stay as stored; _live skips them
    payload["deleted"] = [tomb for tomb in payload.get("deleted", []) if isinstance(tomb, dict)] if isinstance(payload.get("deleted"), list) else []
    payload["ops_seen"] = [item for item in payload.get("ops_seen", []) if isinstance(item, str)] if isinstance(payload.get("ops_seen"), list) else []
    floor = payload.get("protected_wallet_dec", "0")
    payload["protected_wallet_dec"] = str(floor) if isinstance(floor, (str, int, float)) and not isinstance(floor, bool) else "0"
    return payload


def _apply_one(payload: dict, op: Any, index: int, account: str, at: float) -> None:
    if not isinstance(op, dict) or op.get("type") not in {"add", "set", "remove", "floor"}:
        raise StoreRefusal("each change needs a type: add, set, remove or floor", op_index=index)
    kind = op["type"]
    stamp = {"updated_at": at, "updated_by": account}
    if kind == "add":
        rule = _clean_new_rule(op.get("rule"))
        if rule["id"] in _dead(payload):
            raise StoreRefusal("this route was removed", 409, "removed", index)
        if any(_is_rule(item) and item["id"] == rule["id"] for item in payload["rules"]):
            raise StoreRefusal("a route with this id already exists", 409, "exists", index, rule["id"])
        existing = _duplicate_of(payload, rule)
        if existing:
            raise StoreRefusal("another device already has this route", 409, "duplicate", index, existing)
        payload["rules"].append({**rule, **stamp})
    elif kind == "set":
        route_id = op.get("id")
        fields = op.get("fields") if "fields" in op else ({op.get("field"): op.get("value")} if "field" in op else None)
        if route_id in _dead(payload):
            raise StoreRefusal("this route was removed on another device", 409, "removed", index)
        at_index = next((n for n, item in enumerate(payload["rules"]) if _is_rule(item) and item["id"] == route_id), None)
        if at_index is None:
            raise StoreRefusal("this route is not in the stored setup", 409, "missing", index)
        changed = _apply_fields(payload["rules"][at_index], fields)
        existing = _duplicate_of(payload, changed)
        if existing:
            raise StoreRefusal("another route already has this region, resource, kind and target", 409, "duplicate", index, existing)
        payload["rules"][at_index] = {**changed, **stamp}
    elif kind == "remove":
        route_id = op.get("id")
        if not isinstance(route_id, str) or not route_id:
            raise StoreRefusal("remove needs a route id", op_index=index)
        if route_id not in _dead(payload):
            payload["deleted"].append({"id": route_id, "at": at, "by": account})
            payload["rules"] = [item for item in payload["rules"] if not (_is_rule(item) and item["id"] == route_id)]
    else:
        value = str(op.get("value", "")).replace(",", "").strip()
        if not FLOOR_PATTERN.fullmatch(value):
            raise StoreRefusal("protected wallet DEC must be zero or greater", op_index=index)
        try:
            Decimal(value)
        except InvalidOperation:
            raise StoreRefusal("protected wallet DEC must be zero or greater", op_index=index) from None
        payload["protected_wallet_dec"] = value
        payload["protected_updated_at"] = at


def _snapshot(folder: Path, current: dict, at: float) -> None:
    """Keep the version about to be replaced; the last HISTORY_KEEP saved versions stay (named <revision>-<time>, so they sort by revision)."""
    history = folder / "history" / "routing"
    history.mkdir(parents=True, exist_ok=True, mode=0o700)
    player_space._atomic_write(history / f"{current['revision']:08d}-{int(at)}.json", current)
    for old in sorted(history.glob("*.json"))[:-HISTORY_KEEP]:
        old.unlink()


def apply_ops(root: Path, account: str, ops: Any, *, if_match: str | None = None) -> tuple[dict, list[dict]]:
    """Apply one batch to the stored setup and return (document, merged duplicates). Refusals raise StoreRefusal with the current document attached."""
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS:
        raise StoreRefusal(f"send 1 to {MAX_OPS} changes")
    ids = [op.get("op_id") if isinstance(op, dict) else None for op in ops]
    if any(not isinstance(item, str) or not ID_PATTERN.fullmatch(item) for item in ids) or len(set(ids)) != len(ids):
        raise StoreRefusal("each change needs its own op_id")
    with player_space.locked(root, account) as folder:
        path = folder / "routing.json"
        current = player_space._read_file(path)
        try:
            if if_match is not None and (current is None or player_space.etag(current) != if_match):
                raise StoreRefusal("the stored routing changed since you opened it", 412, "stale")
            payload = _base_payload(current)
            seen = set(payload["ops_seen"])
            fresh = [(index, op) for index, op in enumerate(ops) if op["op_id"] not in seen]
            if not fresh and current is not None:
                return current, []
            at = _now()
            merged = merge_duplicates(payload, at)
            for index, op in fresh:
                try:
                    _apply_one(payload, op, index, account, at)
                except StoreRefusal as refusal:
                    refusal.op_index = index if refusal.op_index is None else refusal.op_index
                    raise
            payload["ops_seen"] = (payload["ops_seen"] + [op["op_id"] for _index, op in fresh])[-OPS_SEEN_KEEP:]
            payload["deleted"] = payload["deleted"][-TOMBSTONES_KEEP:]
            player_space.validate_payload("routing", payload)
        except StoreRefusal as refusal:
            refusal.current = current
            raise
        except player_space.SpaceError as exc:
            refusal = StoreRefusal(str(exc), exc.status)
            refusal.current = current
            raise refusal from None
        if current is None:
            revision, generation = 1, secrets.token_hex(8)
        else:
            _snapshot(folder, current, at)
            revision, generation = current["revision"] + 1, current["generation"]
        document = {"schema_version": player_space.SCHEMA_VERSION, "account": account, "kind": "routing", "revision": revision,
                    "generation": generation, "saved_at": int(at),
                    "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(), "payload": payload}
        player_space._atomic_write(path, document)
        return document, merged


def read(root: Path, account: str) -> dict | None:
    document = player_space.read(root, account, "routing")
    if document is not None:
        keys = [route_key(rule) for rule in _live(_base_payload(document))]
        if len(keys) != len(set(keys)):   # plan 12: any stored duplicate is visible in the log (it is merged at the next change)
            _log.warning("routing_duplicate_stored count=%d", len(keys) - len(set(keys)))
    return document


def stored_setup(root: Path, account: str, etag: Any, rule_ids: Any) -> tuple[list[dict], str, dict]:
    """The routes a run may price: exactly the live routes named by `rule_ids` of the stored document whose ETag is `etag`, and its protected DEC.
    Raises StoreRefusal 412 when the stored setup changed since the page loaded it, 409 for an unknown or removed id."""
    if not isinstance(rule_ids, list) or not rule_ids or len(rule_ids) > player_space.MAX_ENTRIES or any(not isinstance(item, str) for item in rule_ids) \
            or len(set(rule_ids)) != len(rule_ids):
        raise StoreRefusal("name the stored routes to price")
    return setup_from(player_space.read(root, account, "routing"), etag, rule_ids)


def setup_from(document: dict | None, etag: Any, rule_ids: Any) -> tuple[list[dict], str, dict]:
    """`stored_setup` for a document already read -- this server's own, or the account home's (, CERES_ACCOUNT_HOME)."""
    if not isinstance(rule_ids, list) or not rule_ids or len(rule_ids) > player_space.MAX_ENTRIES or any(not isinstance(item, str) for item in rule_ids) \
            or len(set(rule_ids)) != len(rule_ids):
        raise StoreRefusal("name the stored routes to price")
    if document is None or document.get("exists") is False:
        raise StoreRefusal("there is no stored routing for this account", 409, "missing")
    if not isinstance(etag, str) or player_space.etag(document) != etag:
        refusal = StoreRefusal("your routing changed on another device", 412, "stale")
        refusal.current = document
        raise refusal
    payload = _base_payload(document)
    live = {rule["id"]: rule for rule in _live(payload)}
    missing = [item for item in rule_ids if item not in live]
    if missing:
        raise StoreRefusal("a route is not in the stored setup", 409, "removed" if set(missing) & _dead(payload) else "missing")
    rules = [{key: value for key, value in live[item].items() if key in RULE_FIELDS} for item in rule_ids]
    return rules, payload["protected_wallet_dec"], document
