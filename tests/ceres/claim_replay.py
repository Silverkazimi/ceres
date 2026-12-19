""": replay of a confirmed SPS claim through the real Ceres routes on a simulated clock.

The page side is the same as wallet-settle.js `pollPayout`: after /api/wallet/claim/verify answers confirmed, it asks
/api/wallet/claim/payout about once a second for up to 60 s and stops at the first payout (or `final`).
The world side models the real timing measured on 22 Nov 2026:
- Hive block `claim_block` is produced at t = 0; Hive makes one block every 3 s.
- The SPS validator API lags the Hive head by `lag_s` seconds (18-30 s measured): its /status `last_block` at time t is
  claim_block + floor((t - lag_s) / 3). The payout sits at claim_block + 3, so it is readable at t = 9 + lag_s.
- The game confirms the claim (/transactions/lookup) at `confirm_s` (about 7 s measured).
- Every validator read takes `read_s` seconds (1.0-1.5 s measured).
Only the outside world is simulated (the game lookup transport and the validator reads); every Ceres line runs for real.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace

from fastapi.testclient import TestClient

from ceres import claim_payout, routes_wallet
from ceres.app import create_app
from ceres.config import CeresConfig

POLL_S, STEP_S = 60.0, 1.0   # wallet-settle.js PAYOUT_POLL_MS / PAYOUT_STEP_MS


@dataclass
class Replay:
    verdict: dict
    verify_took_s: float
    payout: dict | None
    payout_at_s: float | None       # simulated time (claim at 0) when the page got the payout
    stopped_at_s: float             # simulated time the page stopped asking
    asks: int
    reads: list = field(default_factory=list)


def run(monkeypatch, tmp_path, *, lookup: dict, blocks: dict, claim_block: int, player: str, nonce: str, lag_s: float,
        confirm_s: float = 7.0, read_s: float = 1.2, validator_answers: bool = True) -> Replay:
    clock = [0.0]
    reads = []

    def now():
        return clock[0]

    def sleep(seconds):
        clock[0] += max(0.0, seconds)

    def validator_read(path, timeout=5):
        reads.append((round(clock[0], 1), path))
        if not validator_answers:      # a validator that never answers: every read costs its whole timeout
            clock[0] += timeout
            raise TimeoutError("validator did not answer")
        clock[0] += read_s
        last = claim_block + math.floor((clock[0] - lag_s) / 3)
        if path == "/status":
            return {"status": "running", "last_block": last}
        number = int(path.rsplit("/", 1)[1])
        return blocks.get(number, []) if number <= last else []

    class Game:
        def __init__(self, *args, **kwargs):
            pass

        def get_json(self, url):
            return SimpleNamespace(data=lookup if clock[0] >= confirm_s else {"trx_info": None})

    monkeypatch.setenv("CERES_CLIENT_LIMITS", "off")
    monkeypatch.setattr(routes_wallet, "FixedGetTransport", Game)
    monkeypatch.setattr(claim_payout, "_read", validator_read)
    monkeypatch.setattr(claim_payout, "time", SimpleNamespace(monotonic=now, sleep=sleep, time=now))
    kwdefaults = getattr(claim_payout.find_payout, "__kwdefaults__", None) or {}
    for name, value in (("sleep", sleep), ("now", now)):   # code that bound the real clock at definition time
        if name in kwdefaults:
            monkeypatch.setitem(claim_payout.find_payout.__kwdefaults__, name, value)
    if hasattr(claim_payout, "_blocks"):
        claim_payout._blocks.clear()

    tx = lookup["trx_info"]["id"]
    app = create_app(CeresConfig(root=tmp_path, player=player, card_art_cache_enabled=False))
    with TestClient(app) as client:
        clock[0] = confirm_s                       # the page's check that finds the game's answer
        verdict = client.post("/api/wallet/claim/verify", json={"tx_id": tx, "nonce": nonce}).json()
        verify_took = clock[0] - confirm_s
        payout, payout_at, asks = verdict.get("payout"), None, 0
        if payout:
            payout_at = clock[0]
        elif verdict.get("status") == "confirmed":
            end = clock[0] + POLL_S
            while clock[0] < end:
                asks += 1
                answer = client.post("/api/wallet/claim/payout",
                                     json={"tx_id": tx, "block_num": verdict.get("block_num"), "total": verdict.get("total")})
                body = answer.json() if answer.status_code == 200 else {}
                if body.get("payout"):
                    payout, payout_at = body["payout"], clock[0]
                    break
                if body.get("final"):
                    break
                left = end - clock[0]
                if left <= 0:
                    break
                sleep(min(STEP_S, left))
        if hasattr(claim_payout, "_blocks"):
            claim_payout._blocks.clear()
    return Replay(verdict, verify_took, payout, payout_at, clock[0], asks, reads)
