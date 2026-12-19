"""IN-1284: what a confirmed SPS reward claim paid, from the SPS validator's own payout transactions.

The game's `/transactions/lookup` result for a claim says success and the claim total only. The game then pays it on the
SPS validator chain a few seconds later: `stake_tokens_multi` to the player (his staked share) and one per reward delegate
(`delegated_from` = the player); the stake change auto-claims his staking rewards into liquid SPS (IN-1274). Those
transactions' result events carry his new absolute SPS and SPSP balances. An invented example (the test fixture): claim in
Hive block 100000000, payout in validator block 100000002 (+2 blocks, 6 s): SPSP 212345.118 -> 212473.752, SPS 0 -> 41.207,
delegates 42.388.
: the real validator API lags the Hive head by 18-30 s and the 22 Nov payout sat at claim + 3 blocks, so the payout
is readable 27-39 s after the claim, long after the game confirms (~7 s). So verify no longer waits for it: the page asks
/api/wallet/claim/payout about once a second for up to 60 s, and every ask is one bounded pass (:func:`payout_pass`): one
/status read, then the readable blocks claim+1 .. claim+WINDOW_BLOCKS (blocks already read are cached; a processed block never
changes). Every read shares the pass's deadline, and its connect (all resolved addresses together) plus TLS handshake is capped
as a whole (CONNECT_S), not per address or socket call (a 5 s socket timeout let one real read take 8.98 s). The name lookup
(getaddrinfo) itself has no time limit here and is not part of that cap.
A payout counts only if his staked increase plus the delegator amounts equals the game's claim total (within 0.002 SPS)."""
from __future__ import annotations

import json
import logging
import select
import socket
import ssl
import threading
import time
from collections import OrderedDict
from decimal import Decimal
from http.client import HTTPSConnection

from . import fixture_upstream

HOST = "splinterlands-validator-api.splinterlands.com"
MAX_BYTES = 1048576
READ_TIMEOUT_S = 5
CONNECT_S = 2.5          # connect + TLS handshake together, hard
WINDOW_BLOCKS = 6        # 18 s of chain at 3 s per block (22 Nov payout: claim + 3)
PASS_S = 4.0             # one /api/wallet/claim/payout ask, all reads together
POLL_S = 60.0            # how long the page keeps asking after the game confirms (page side, wallet-settle.js)
STEP_S = 1.0
CACHE_BLOCKS = 32
log = logging.getLogger("ceres.claim_payout")
THOUSANDTH = Decimal("0.001")
TOTAL_TOLERANCE = Decimal("0.002")


def _connect(host: str, timeout: float, port: int = 443) -> HTTPSConnection:
    """An HTTPS connection whose TCP connect (all resolved addresses together) plus TLS handshake finish within `timeout`
    seconds in total, or TimeoutError. The name lookup is not bounded."""
    deadline = time.monotonic() + timeout
    raw, err = None, None
    for family, kind, proto, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("validator connect ran out of time")
        candidate = socket.socket(family, kind, proto)
        candidate.settimeout(left)
        try:
            candidate.connect(address)
            raw = candidate
            break
        except OSError as exc:
            candidate.close()
            err = exc
    if raw is None:
        raise err or TimeoutError("validator host has no address")
    try:
        tls = ssl.create_default_context().wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False)
        tls.setblocking(False)
        while True:
            try:
                tls.do_handshake()
                break
            except ssl.SSLWantReadError:
                wanted = ([tls], [])
            except ssl.SSLWantWriteError:
                wanted = ([], [tls])
            left = deadline - time.monotonic()
            if left <= 0 or not any(select.select(*wanted, [], left)[:2]):
                raise TimeoutError("validator connect and TLS handshake ran out of time")
    except BaseException:
        raw.close()
        raise
    connection = HTTPSConnection(host, timeout=max(0.1, deadline - time.monotonic()))
    connection.sock = tls
    return connection


def _read(path: str, timeout: float = READ_TIMEOUT_S):
    limit = max(0.1, min(READ_TIMEOUT_S, timeout))
    read_deadline = time.monotonic() + limit
    if fixture_upstream.enabled():
        connection = fixture_upstream.connection(HOST)
    else:
        connection = _connect(HOST, min(CONNECT_S, limit))
        connection.sock.settimeout(max(0.1, read_deadline - time.monotonic()))
    try:
        connection.request("GET", path, headers={"Accept": "application/json", "User-Agent": "Ceres-claim-payout"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"validator {path} answered {response.status}")
        payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("validator response exceeds the size limit")
        return json.loads(payload, parse_float=Decimal)
    finally:
        connection.close()


def _json(value):
    return json.loads(value, parse_float=Decimal) if isinstance(value, str) else value


def _amount(value) -> Decimal:
    return Decimal(str(value)).quantize(THOUSANDTH)


def _text(value: Decimal) -> str:
    return format(value.quantize(THOUSANDTH), "f")


def payout_from_block(transactions, player: str, block_num: int, total=None) -> dict | None:
    """One validator block -> the claim payout for `player`, or None when the block holds no stake to him, or (when the
    game's claim `total` is given) when his staked increase plus the delegator amounts is not that total (within 0.002)."""
    if not isinstance(transactions, list):
        return None
    own, delegated, delegates = [], Decimal(0), set()
    for tx in sorted((t for t in transactions if isinstance(t, dict)), key=lambda t: t.get("index") or 0):
        if tx.get("type") != "stake_tokens_multi" or tx.get("success") is not True:
            continue
        data = _json(tx.get("data")) or {}
        if data.get("token") != "SPS" or not isinstance(data.get("multi"), list):
            continue
        if data.get("to_player") == player and not data.get("delegated_from"):
            own.append(tx)
        elif data.get("delegated_from") == player:
            delegated += sum((_amount(m.get("qty")) for m in data["multi"] if isinstance(m, dict)), Decimal(0))
            delegates.add(data.get("to_player"))
    if not own:
        return None
    figures = {"SPS": {}, "SPSP": {}}
    for tx in own:
        for event in (_json(tx.get("result")) or {}).get("events") or []:
            d = event.get("data") if isinstance(event, dict) else None
            if not isinstance(d, dict) or d.get("player") != player or d.get("token") not in figures:
                continue
            f = figures[d["token"]]
            if event.get("object_type") == "balances" and event.get("event_type") == "update":
                f["after"] = _amount(d.get("balance"))
            elif event.get("object_type") == "balance_history":
                f.setdefault("before", _amount(d.get("balance_start")))
                f["change"] = f.get("change", Decimal(0)) + _amount(d.get("amount"))
    if "after" not in figures["SPSP"]:
        return None
    out = {"block_num": block_num, "trx_ids": [t.get("id") for t in own], "delegated": _text(delegated), "delegates": len(delegates)}
    for key, token in (("staked", "SPSP"), ("liquid", "SPS")):
        f = figures[token]
        after = f.get("after")
        change = f.get("change", Decimal(0))
        out[key] = None if after is None else {"before": _text(f.get("before", after - change)), "after": _text(after), "change": _text(change)}
    if total is not None:
        try:
            expected = Decimal(str(total))
        except Exception:
            return None
        if abs(Decimal(out["staked"]["change"]) + delegated - expected) > TOTAL_TOLERANCE:
            return None
    return out


_blocks: OrderedDict = OrderedDict()   # validator block number -> its transactions (a processed block never changes)
_blocks_lock = threading.Lock()


def _block(number: int, read):
    with _blocks_lock:
        if number in _blocks:
            _blocks.move_to_end(number)
            return _blocks[number]
    transactions = read(f"/transactions/{number}")
    if isinstance(transactions, list):
        with _blocks_lock:
            _blocks[number] = transactions
            while len(_blocks) > CACHE_BLOCKS:
                _blocks.popitem(last=False)
    return transactions


def _valid_block(claim_block) -> bool:
    return not isinstance(claim_block, bool) and isinstance(claim_block, int) and claim_block > 0


def payout_pass(player: str, claim_block, total=None, *, budget: float = PASS_S) -> dict:
    """One bounded look: {"payout": figures or None, "final": True when the whole window was read without a payout}.
    Every read shares `budget` seconds; running out (or an unreadable validator) is simply "not yet"."""
    if not _valid_block(claim_block):
        return {"payout": None, "final": True}
    deadline = time.monotonic() + budget

    def read(path):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("claim payout pass ran out of time")
        return _read(path, timeout=left)
    last = claim_block + WINDOW_BLOCKS
    try:
        status = read("/status")
        processed = int(status.get("last_block")) if isinstance(status, dict) and status.get("last_block") is not None else 0
        if processed > last + 40:   # a real page never asks this far past its window: no block reads for a stale or forged block
            return {"payout": None, "final": True}
        for block in range(claim_block + 1, min(processed, last) + 1):
            found = payout_from_block(_block(block, read), player, block, total)
            if found:
                return {"payout": found, "final": True}
        return {"payout": None, "final": processed >= last}
    except Exception as exc:  # an unreadable validator never turns a confirmed claim into an error
        log.info("claim payout pass for %s block %s: not yet (%s)", player, claim_block, exc)
        return {"payout": None, "final": False}


def find_payout(player: str, claim_block, total=None, *, wait: float = POLL_S, sleep=None, now=None) -> dict | None:
    """Payout of the claim in Hive block `claim_block`, asking about once a second for up to `wait` seconds (the page's own
    schedule, server side; used by tools and tests). None when the validator has not shown it in time."""
    sleep, now = sleep or time.sleep, now or time.monotonic
    if not _valid_block(claim_block):
        return None
    deadline = now() + wait
    while True:
        left = deadline - now()
        if left <= 0:
            return None
        answer = payout_pass(player, claim_block, total, budget=min(PASS_S, left))
        if answer["payout"] or answer["final"]:
            return answer["payout"]
        left = deadline - now()
        if left <= 0:
            return None
        sleep(min(STEP_S, left))
