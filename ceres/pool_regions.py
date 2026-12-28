"""Which region a player's pool position came from (maintainer 2026-12-27).

The game keeps ONE position per resource for the whole account; `region_uid` only names where a deposit was taken from or where a withdrawal
lands. Every deposit is public on Hive with its region, so the position can be divided by origin: a deposit weighs sqrt(resource x DEC) (what
the pool's shares grow with), a withdrawal of a fraction lowers every region by that fraction, and a withdrawal of everything starts again.
Checked on 2026-12-27 with a real account: the deposits explain Grain, Wood, Stone, Iron and Virtulium to within 2 %, the rest being pool fees.
A division that does not explain the game's position is not returned. Display only: nothing is priced, signed or refused on it.

The account history is read in pages from the newest down, a few seconds per call, and kept in one small file; the page asks again until done.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from http.client import HTTPSConnection
from pathlib import Path

from praetoria.transport import FixedGetTransport

from . import fixture_upstream
from .game_lookup import lookup_trx_info
from .security import validate_player

VERSION = 2
PAGE = 1000
PARALLEL = 4
CALL_SECONDS = 6.0
RECHECK_SECONDS = 10.0
LOOKING_BACK_SECONDS = 60.0               # while older pages are still missing, the newest one is read less often
LOOK_BACKS = 3                            # at most this many players' histories are read at the same time on this server
SETTLING_SECONDS = 600.0                  # a new action may reach Hive before the game's position; older pages cannot explain that
LARGEST = Decimal(10) ** 15
POOLS_OPENED = "2024-05-14T00:00:00"      # the first pool was created that day; nothing older can be a deposit
CLOSE_FIT = (Decimal("0.97"), Decimal("1.04"))   # enough to stop reading: older deposits would no longer fit in
WHOLE_FIT = (Decimal("0.97"), Decimal("1.6"))    # everything was read: the rest is the fees the pool earned
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_running = threading.BoundedSemaphore(LOOK_BACKS)


class Unavailable(Exception):
    pass


def _path(snapshots: Path, player: str) -> Path:
    return Path(snapshots) / f"pool-regions-{validate_player(player)}.json"


def _load(path: Path) -> dict:
    try:
        state = json.loads(path.read_text())
        if state.get("version") == VERSION and isinstance(state["actions"], list) and isinstance(state["top"], int) and isinstance(state["bottom"], int):
            return state
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    return {"version": VERSION, "top": None, "bottom": None, "bottom_time": None, "checked": 0, "done": False, "explained": [], "actions": []}


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle)
    os.replace(name, path)


def read_page(account: str, start: int) -> list:
    """Up to PAGE history rows ending at `start` (-1 = newest), checked to be without gaps."""
    connection = fixture_upstream.connection("api.hive.blog") if fixture_upstream.enabled() else HTTPSConnection("api.hive.blog", timeout=8)
    try:
        limit = PAGE if start < 0 else min(PAGE, start + 1)
        connection.request("POST", "/", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "condenser_api.get_account_history",
                                                    "params": [account, start, limit]}), {"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(12_000_001)
        if response.status != 200 or len(raw) > 12_000_000:
            raise Unavailable("history page")
        rows = json.loads(raw).get("result")
    except (OSError, ValueError, AttributeError) as exc:
        raise Unavailable("history page") from exc
    finally:
        connection.close()
    return checked_rows(rows, start)


def checked_rows(rows, start: int) -> list:
    if not isinstance(rows, list) or not rows:
        raise Unavailable("empty history page")
    try:
        indexes = [row[0] for row in rows]
        complete = all(b == a + 1 for a, b in zip(indexes, indexes[1:])) and all(isinstance(row[1]["timestamp"], str) for row in rows)
    except (TypeError, KeyError, IndexError) as exc:
        raise Unavailable("malformed history page") from exc
    if not complete or (start >= 0 and indexes[-1] != start):
        raise Unavailable("history page with a gap")
    return rows


def _amount(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and 0 <= number <= LARGEST else None


def actions_in(rows: list, player: str) -> list[dict]:
    """The player's own land pool deposits and withdrawals in these rows; the game's verdict is still open (`ok` None).
    The game files operation i >= 1 of one transaction under "<tx>-<i>" ()."""
    found = []
    for index, row in rows:
        name, body = (row.get("op") or [None, None])[:2]
        if name != "custom_json" or not isinstance(body, dict) or body.get("id") != "sm_land_operation" or "_liquidity" not in str(body.get("json")):
            continue
        if player not in (body.get("required_posting_auths") or []) + (body.get("required_auths") or []):
            continue
        try:
            payload = json.loads(body["json"])
        except ValueError:
            continue
        for op in payload if isinstance(payload, list) else [payload]:
            if not isinstance(op, dict) or not op.get("region_uid") or not isinstance(op.get("resource_symbol"), str):
                continue
            part_of = row.get("op_in_trx") or 0
            action = {"index": index, "tx": f"{row.get('trx_id')}-{part_of}" if part_of else row.get("trx_id"), "time": row["timestamp"], "symbol": op["resource_symbol"], "region": str(op["region_uid"]), "ok": None}
            resource, dec, part = (_amount(op.get(key)) for key in ("resource_amount", "dec_amount", "shares_out"))
            if op.get("op") == "add_liquidity" and resource and dec:
                found.append({**action, "kind": "add", "weight": str((resource * dec).sqrt())})
            elif op.get("op") == "remove_liquidity" and part and part <= 1:
                found.append({**action, "kind": "remove", "part": str(part)})
    return found


def divide(actions: list[dict], symbol: str) -> tuple[dict[str, Decimal], bool]:
    """Weight per region after every accepted action in order, and whether a complete withdrawal makes older ones irrelevant."""
    weights: dict[str, Decimal] = {}
    emptied = False
    for action in sorted((a for a in actions if a["symbol"] == symbol and a["ok"]), key=lambda a: a["index"]):
        if action["kind"] == "add":
            weights[action["region"]] = weights.get(action["region"], Decimal(0)) + Decimal(action["weight"])
        else:
            left = 1 - Decimal(action["part"])
            weights = {region: weight * left for region, weight in weights.items() if left}
            emptied = emptied or not left
    return weights, emptied


def _fits(weights: dict[str, Decimal], size: Decimal, limits) -> bool:
    total = sum(weights.values(), Decimal(0))
    return total > 0 and limits[0] <= size / total <= limits[1]


def _at_start(state: dict) -> bool:
    return state["bottom"] == 0 or (state["bottom_time"] or "9") < POOLS_OPENED


def _finished(state: dict, symbol: str, size: Decimal) -> bool:
    weights, emptied = divide(state["actions"], symbol)
    too_much = sum(weights.values(), Decimal(0)) * CLOSE_FIT[0] > size      # older deposits would only add to it
    return emptied or too_much or _at_start(state) or _fits(weights, size, CLOSE_FIT)


def _verdict(tx: str) -> dict | None:
    transport = FixedGetTransport(timeout=6, retries=0)
    return lookup_trx_info(lambda url: transport.get_json(url, settled=True), tx)


def _judge(state: dict, symbols, verdict, pool, now: float, late) -> bool:
    """Ask the game about actions it has not answered yet, newest first, until `late()`. False while some answers are missing."""
    waiting: dict[str, list[dict]] = {}
    for action in state["actions"]:
        if action["ok"] is None and action["symbol"] in symbols:
            waiting.setdefault(action["tx"], []).append(action)

    def ask(tx):
        try:
            return tx, True, verdict(tx)
        except Exception:  # noqa: BLE001 -- one unreadable answer is asked again on the next call
            return tx, False, None
    whole, open_ids = True, list(waiting)[::-1]
    for first in range(0, len(open_ids), PARALLEL):
        if late():
            return False
        for tx, read, info in pool.map(ask, open_ids[first:first + PARALLEL]):
            for action in waiting[tx]:
                if read and info is not None and isinstance(info.get("success"), bool):
                    action["ok"] = info["success"]
                elif read and _age(action, now) > 3600:      # no record, or never decided
                    action["ok"] = False
                else:
                    whole = False
    return whole


def _age(action: dict, now: float) -> float:
    return now - datetime.fromisoformat(action["time"]).replace(tzinfo=timezone.utc).timestamp()


def _settling(state: dict, symbol: str, size: Decimal, now: float) -> bool:
    """A position that was explained before and stopped fitting through an action of the last minutes: the game's figure still lags."""
    weights, emptied = divide(state["actions"], symbol)
    fits = _fits(weights, size, WHOLE_FIT if emptied or _at_start(state) else CLOSE_FIT)
    return symbol in state["explained"] and not fits and any(a["symbol"] == symbol and _age(a, now) < SETTLING_SECONDS for a in state["actions"])


def _open(state: dict, symbol: str) -> bool:
    return any(action["symbol"] == symbol and action["ok"] is None for action in state["actions"])


def _advance(state: dict, player: str, sizes: dict[str, Decimal], *, page, verdict, clock, now: float) -> bool:
    """Read on for up to CALL_SECONDS. True when every position is explained or cannot be explained by reading more."""
    until = clock() + CALL_SECONDS
    with ThreadPoolExecutor(PARALLEL) as pool:
        if state["top"] is None or now - state["checked"] > (RECHECK_SECONDS if state["done"] else LOOKING_BACK_SECONDS):
            newest = page(player, -1)
            if state["top"] is None:
                state.update(top=newest[-1][0], bottom=newest[0][0], bottom_time=newest[0][1]["timestamp"], actions=actions_in(newest, player))
            head = newest[-1][0]
            while state["top"] < head:
                end = min(state["top"] + PAGE, head)
                rows = newest if newest[0][0] <= state["top"] + 1 else page(player, end)
                fresh = [row for row in rows if row[0] > state["top"]]
                if not fresh or fresh[0][0] != state["top"] + 1:
                    raise Unavailable("history page with a gap")
                state["actions"] += actions_in(fresh, player)
                state["top"] = fresh[-1][0]
                if clock() > until:
                    return False
            state["checked"] = now
        while True:
            answered = _judge(state, sizes, verdict, pool, now, lambda: clock() > until)
            # Older pages cannot help a symbol whose newest actions are not decided or not yet in the game's figure; the others go on.
            waiting = [symbol for symbol, size in sizes.items() if _open(state, symbol) or _settling(state, symbol, size, now)]
            if all(symbol in waiting or _finished(state, symbol, size) for symbol, size in sizes.items()):
                return answered and not waiting
            if clock() > until:
                return False
            starts = [state["bottom"] - 1 - PAGE * step for step in range(PARALLEL)]
            for rows in pool.map(lambda start: page(player, start), [start for start in starts if start >= 0]):
                if rows[-1][0] != state["bottom"] - 1:
                    raise Unavailable("history page with a gap")
                state["actions"] = actions_in(rows, player) + state["actions"]
                state.update(bottom=rows[0][0], bottom_time=rows[0][1]["timestamp"])


def shares_by_region(snapshots: Path, player: str, positions: dict, *, page=read_page, verdict=_verdict, clock=time.monotonic, now: float | None = None) -> dict:
    """{"done", "shares": {symbol: {region: part of the position, 0..1}}, "whole": [symbol]}. A symbol whose deposits do not explain the
    position, or with a deposit the game has not answered for yet, is left out. `whole` lists the symbols read back to an empty position;
    for any other a few percent may come from older deposits in another region."""
    sizes = {}
    for symbol, row in positions.items():
        resource, dec = _amount(row.get("resource_amount")), _amount(row.get("dec_amount"))
        if resource and dec:
            sizes[symbol] = (resource * dec).sqrt()
    if not sizes:
        return {"done": True, "shares": {}, "whole": []}
    with _guard:
        lock = _locks.setdefault(player, threading.Lock())
    path = _path(snapshots, player)

    def stored() -> dict:      # busy: what is on file, without reading on
        shares, whole = _division(_load(path), sizes)
        return {"done": False, "shares": shares, "whole": whole}
    if not lock.acquire(timeout=0.2):
        return stored()
    if not _running.acquire(blocking=False):
        lock.release()
        return stored()
    try:
        state = _load(path)
        done = False
        try:
            done = _advance(state, player, sizes, page=page, verdict=verdict, clock=clock, now=time.time() if now is None else now)
        except Unavailable:
            pass      # what is known already is still answered; the page asks again
        finally:
            if state["top"] is not None:
                state["done"] = done
                state["explained"] = sorted(set(state["explained"]) | set(_division(state, sizes)[0]))
                _save(path, state)
    finally:
        _running.release()
        lock.release()
    shares, whole = _division(state, sizes)
    return {"done": done, "shares": shares, "whole": whole}


def _division(state: dict, sizes: dict[str, Decimal]) -> tuple[dict, list[str]]:
    shares, whole = {}, []
    for symbol, size in sizes.items():
        weights, emptied = divide(state["actions"], symbol)
        complete = emptied or _at_start(state)
        if not _open(state, symbol) and _fits(weights, size, WHOLE_FIT if complete else CLOSE_FIT):
            whole += [symbol] if complete else []
            total = sum(weights.values())
            shares[symbol] = {region: format((weight / total).quantize(Decimal("0.000001")), "f") for region, weight in weights.items() if weight > 0}
    return shares, whole
