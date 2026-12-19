""": a confirmed SPS claim gets its Staked / Liquid split on screen even though the SPS validator shows the payout
only 27-39 s after the claim. Invented accounts, amounts and ids; the shape, order and delays follow a real claim:
- the game's lookup answers with the bare claim result (one land_mining row, the total only), about 7 s after the claim;
- the validator lags the Hive head 18-30 s and the payout sits at claim + 3 (readable 27-39 s after the claim);
- the payout block holds another player's claim_staking_rewards first, then the claimant's stake_tokens_multi and one
  per reward delegate (three-way split); every validator read takes 1.2 s.
Runs the real routes on a simulated clock (tests/ceres/claim_replay.py)."""
import hashlib
import json

import pytest

from . import claim_replay

PLAYER = "sample-claimant"
DELEGATES = (("sample-delegate-a", "18.518"), ("sample-delegate-b", "9.259"), ("sample-delegate-c", "3.087"))
CLAIM_BLOCK = 50000000
TOTAL = "123.456"
NONCE = "0123456789abcdef"
STAKED_BEFORE, STAKED_CHANGE, STAKED_AFTER = "1000.000", "92.592", "1092.592"
LIQUID_BEFORE, LIQUID_CHANGE, LIQUID_AFTER = "7.250", "4.125", "11.375"


def _id(label: str) -> str:
    return hashlib.sha1(f"ir9586-invented-{label}".encode()).hexdigest()


TX = _id("claim")


def _tx(index, block, kind, player, data, events=()):
    return {"id": _id(f"{block}-{index}"), "block_id": _id(f"block-{block}"), "prev_block_id": _id(f"block-{block - 1}"),
            "type": kind, "player": player, "data": json.dumps(data), "success": True, "error": None, "block_num": block,
            "index": index, "created_date": "2026-01-01T00:00:09.000Z", "result": json.dumps({"events": list(events)})}


def _balance(player, token, before, change, after, block, kind):
    return [{"object_type": "balances", "event_type": "update", "data": {"player": player, "token": token, "balance": after}},
            {"object_type": "balance_history", "event_type": "insert",
             "data": {"player": player, "token": token, "amount": change, "balance_start": before, "balance_end": after,
                      "block_num": block, "trx_id": _id(f"hist-{player}-{token}"), "type": kind}}]


def payout_block(block):
    other = _tx(0, block, "claim_staking_rewards", "sample-other", {"token": "SPS", "app": "sample/1.0", "n": "x"},
                _balance("sample-other", "SPS", "1.000", "2.000", "3.000", block, "claim_staking_rewards_staking_rewards"))
    own = _tx(1, block, "stake_tokens_multi", "sample-admin",
              {"token": "SPS", "to_player": PLAYER, "multi": [{"from": "$REWARD_POOLS_LAND", "qty": float(STAKED_CHANGE)}]},
              _balance(PLAYER, "SPS", LIQUID_BEFORE, LIQUID_CHANGE, LIQUID_AFTER, block, "claim_staking_rewards_staking_rewards")
              + _balance(PLAYER, "SPSP", STAKED_BEFORE, STAKED_CHANGE, STAKED_AFTER, block, "stake_tokens"))
    delegated = [_tx(2 + i, block, "stake_tokens_multi", "sample-admin",
                     {"token": "SPS", "to_player": name, "multi": [{"from": "$REWARD_POOLS_LAND", "qty": float(qty)}],
                      "delegated_from": PLAYER}) for i, (name, qty) in enumerate(DELEGATES)]
    return [other, own, *delegated]


def world():
    lookup = {"trx_info": {"id": TX, "block_id": _id("block-claim"), "prev_block_id": _id("block-before"), "type": "claim_rewards",
                           "player": PLAYER, "data": json.dumps({"app": "ceres/0.0.0", "n": NONCE}), "success": True, "error": None,
                           "block_num": CLAIM_BLOCK, "created_date": "2026-01-01T00:00:00.000Z",
                           "result": json.dumps({"balances": [{"type": "land_mining", "token": "SPS", "balance": TOTAL}], "result": [0, 0, 0, 0, 0, None]}),
                           "steem_price": None, "sbd_price": None}}
    blocks = {n: [_tx(0, n, "token_transfer", "sample-other", {"token": "DEC", "to": "sample-x", "qty": 1})] for n in range(CLAIM_BLOCK + 1, CLAIM_BLOCK + 7)}
    blocks[CLAIM_BLOCK + 3] = payout_block(CLAIM_BLOCK + 3)
    return lookup, blocks


@pytest.mark.parametrize("lag_s", [18, 24, 30])
def test_the_split_arrives_after_the_confirm_within_the_pages_window(monkeypatch, tmp_path, lag_s):
    lookup, blocks = world()
    replay = claim_replay.run(monkeypatch, tmp_path, lookup=lookup, blocks=blocks, claim_block=CLAIM_BLOCK, player=PLAYER,
                              nonce=NONCE, lag_s=lag_s, confirm_s=7.0, read_s=1.2)
    assert replay.verdict["status"] == "confirmed" and replay.verdict["total"] == TOTAL
    assert "payout" not in replay.verdict and replay.verify_took_s == 0   # the total at once, never a guessed split
    assert replay.payout is not None, replay.reads
    assert replay.payout["staked"] == {"before": STAKED_BEFORE, "after": STAKED_AFTER, "change": STAKED_CHANGE}
    assert replay.payout["liquid"] == {"before": LIQUID_BEFORE, "after": LIQUID_AFTER, "change": LIQUID_CHANGE}
    assert (replay.payout["delegated"], replay.payout["delegates"], replay.payout["block_num"]) == ("30.864", 3, CLAIM_BLOCK + 3)
    assert 9 + lag_s <= replay.payout_at_s <= 9 + lag_s + 5
    # every block is read once (the block cache); each ask is one /status plus new blocks only
    paths = [p for _, p in replay.reads if p != "/status"]
    assert len(paths) == len(set(paths)) and len(paths) == 3


def test_a_validator_that_never_shows_the_payout_ends_quietly_after_60_s(monkeypatch, tmp_path):
    # the validator answers but never reaches the payout block (lag beyond the window): the page stops at 60 s
    lookup, blocks = world()
    replay = claim_replay.run(monkeypatch, tmp_path, lookup=lookup, blocks=blocks, claim_block=CLAIM_BLOCK, player=PLAYER,
                              nonce=NONCE, lag_s=600, confirm_s=7.0, read_s=1.2)
    assert replay.verdict["status"] == "confirmed" and replay.verdict["total"] == TOTAL
    assert replay.payout is None
    assert 7 + 60 <= replay.stopped_at_s <= 7 + 60 + 5


def test_a_validator_that_never_answers_ends_quietly_after_60_s(monkeypatch, tmp_path):
    lookup, blocks = world()
    replay = claim_replay.run(monkeypatch, tmp_path, lookup=lookup, blocks=blocks, claim_block=CLAIM_BLOCK, player=PLAYER,
                              nonce=NONCE, lag_s=24, validator_answers=False)
    assert replay.verdict["status"] == "confirmed" and replay.verdict["total"] == TOTAL
    assert replay.payout is None
    assert 7 + 60 <= replay.stopped_at_s <= 7 + 60 + 5
    # each ask is bounded by its own pass budget: no read waited longer than PASS_S
    from ceres import claim_payout
    assert replay.asks >= 60 / (claim_payout.PASS_S + 1) - 1


def test_the_payout_endpoint_refuses_a_malformed_reference(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from ceres.app import create_app
    from ceres.config import CeresConfig
    monkeypatch.setenv("CERES_CLIENT_LIMITS", "off")
    with TestClient(create_app(CeresConfig(root=tmp_path, player=PLAYER, card_art_cache_enabled=False))) as client:
        for body in ({"tx_id": "x", "block_num": 1, "total": "1.000"}, {"tx_id": TX, "block_num": True, "total": "1.000"},
                     {"tx_id": TX, "block_num": 0, "total": "1.000"}, {"tx_id": TX, "block_num": 5, "total": "1e9"}, []):
            assert client.post("/api/wallet/claim/payout", json=body).status_code == 422, body
