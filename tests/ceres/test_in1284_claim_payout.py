"""IN-1284: the claim payout comes from the SPS validator's own payout transactions, read within seconds and bounded.
Fixture: the real validator block 111744986 (17 Nov claim <tx id>, Hive block 111744984), read 18 Nov."""
import json
import time
from decimal import Decimal
from pathlib import Path

import pytest

from ceres import claim_payout

@pytest.fixture(autouse=True)
def _no_cached_blocks():
    claim_payout._blocks.clear()
    yield
    claim_payout._blocks.clear()


BLOCK = json.loads((Path(__file__).parent / "fixtures" / "in1284" / "validator-block-111744986.json").read_text(), parse_float=Decimal)


def test_real_payout_block_gives_the_owner_figures():
    p = claim_payout.payout_from_block(BLOCK, "player0006", 111744986)
    assert p["staked"] == {"before": "444443.509", "after": "444597.698", "change": "154.189"}
    assert p["liquid"] == {"before": "0.000", "after": "50.983", "change": "50.983"}
    assert (p["delegated"], p["delegates"]) == ("51.395", 3)
    assert p["trx_ids"] == ["ed72c2c01845d9915cfe32b6ca5c895ded2d509f"]
    # a delegate's own stake (delegated_from player0006) is not his payout
    assert claim_payout.payout_from_block(BLOCK, "sura-y-colibri", 111744986) is None
    assert claim_payout.payout_from_block([], "player0006", 1) is None


def _fake(monkeypatch, *, processed_by_call, blocks):
    reads = []
    def read(path, timeout=None):
        reads.append(path)
        if path == "/status":
            n = sum(1 for r in reads if r == "/status")
            return {"status": "running", "last_block": processed_by_call[min(n, len(processed_by_call)) - 1]}
        return blocks.get(int(path.rsplit("/", 1)[1]), [])
    monkeypatch.setattr(claim_payout, "_read", read)
    return reads


def test_find_payout_reads_the_next_blocks_and_stops_at_the_payout(monkeypatch):
    reads = _fake(monkeypatch, processed_by_call=[111744990], blocks={111744986: BLOCK})
    p = claim_payout.find_payout("player0006", 111744984, sleep=lambda s: None)
    assert p["block_num"] == 111744986
    assert reads == ["/status", "/transactions/111744985", "/transactions/111744986"]


def test_find_payout_waits_in_seconds_for_the_validator_and_gives_up_at_the_cap(monkeypatch):
    clock = [0.0]
    sleeps = []
    def sleep(s): sleeps.append(s); clock[0] += s
    # the validator reaches the payout block on the third status read (2 s)
    reads = _fake(monkeypatch, processed_by_call=[111744984, 111744985, 111744986], blocks={111744986: BLOCK})
    assert claim_payout.find_payout("player0006", 111744984, sleep=sleep, now=lambda: clock[0])["block_num"] == 111744986
    assert sleeps == [1.0, 1.0]
    # never processed: cap of POLL_S (60 s, the page's window) in 1 s steps, then None
    clock[0] = 0.0; sleeps.clear()
    _fake(monkeypatch, processed_by_call=[111744984], blocks={})
    assert claim_payout.find_payout("player0006", 111744984, sleep=sleep, now=lambda: clock[0]) is None
    assert sum(sleeps) == claim_payout.POLL_S == 60.0
    # processed but no payout in the window: stops after WINDOW_BLOCKS block reads, no waiting
    clock[0] = 0.0; sleeps.clear(); claim_payout._blocks.clear()   # another chain: forget the blocks read above
    reads = _fake(monkeypatch, processed_by_call=[111744984 + claim_payout.WINDOW_BLOCKS + 5], blocks={})
    assert claim_payout.find_payout("player0006", 111744984, sleep=sleep, now=lambda: clock[0]) is None
    assert len([r for r in reads if r.startswith("/transactions/")]) == claim_payout.WINDOW_BLOCKS and not sleeps


def test_an_unreadable_validator_never_breaks_a_confirmed_claim(monkeypatch):
    monkeypatch.setattr(claim_payout, "_read", lambda path, timeout=None: (_ for _ in ()).throw(OSError("down")))
    assert claim_payout.payout_pass("player0006", 111744984) == {"payout": None, "final": False}
    assert claim_payout.payout_pass("player0006", None) == {"payout": None, "final": True}


def test_a_payout_is_accepted_only_when_it_adds_up_to_the_claim_total(monkeypatch):
    # real block: 154.189 staked + 51.395 delegated = 205.584 vs the game's 205.585 (within 0.002)
    assert claim_payout.payout_from_block(BLOCK, "player0006", 111744986, "205.585")["staked"]["change"] == "154.189"
    # an unrelated stake to him in the window (another total) is rejected, so no split is shown
    assert claim_payout.payout_from_block(BLOCK, "player0006", 111744986, "120.000") is None
    assert claim_payout.payout_from_block(BLOCK, "player0006", 111744986, "205.588") is None
    _fake(monkeypatch, processed_by_call=[111744990], blocks={111744986: BLOCK})
    assert claim_payout.find_payout("player0006", 111744984, "99.000", sleep=lambda s: None) is None


def test_one_payout_pass_is_a_true_total_cap(monkeypatch):
    # one /api/wallet/claim/payout ask shares its budget across its reads; each read gets only what is left
    calls = []
    def slow(path, timeout=None):  # a validator that needs 1.2 s per request, honouring the caller's timeout
        calls.append((path, timeout))
        time.sleep(min(1.2, timeout))
        if timeout < 1.2:
            raise TimeoutError("read timed out")
        return {"status": "running", "last_block": 111744990} if path == "/status" else []
    monkeypatch.setattr(claim_payout, "_read", slow)
    started = time.monotonic()
    assert claim_payout.payout_pass("player0006", 111744984, "205.585", budget=1.5) == {"payout": None, "final": False}
    assert time.monotonic() - started < 2.0
    assert calls[0][1] <= 1.5 and len(calls) == 2 and calls[1][1] < 0.4
    assert claim_payout.PASS_S <= 5


def test_blocks_already_read_are_not_read_again(monkeypatch):
    reads = _fake(monkeypatch, processed_by_call=[111744985, 111744990], blocks={111744986: BLOCK})
    assert claim_payout.payout_pass("player0006", 111744984, "205.585") == {"payout": None, "final": False}
    assert claim_payout.payout_pass("player0006", 111744984, "205.585")["payout"]["block_num"] == 111744986
    assert reads == ["/status", "/transactions/111744985", "/status", "/transactions/111744986"]


def test_connect_and_tls_together_are_capped():
    # one real read took 8.98 s in connect + TLS against a 5 s socket timeout. A server that accepts the TCP
    # connection and then never answers the TLS handshake costs at most the cap, not a socket timeout per step.
    import socket
    server = socket.socket(); server.bind(("127.0.0.1", 0)); server.listen(1)
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            claim_payout._connect("127.0.0.1", 0.8, port=server.getsockname()[1])
        assert time.monotonic() - started < 1.3
    finally:
        server.close()


def test_connect_is_capped_across_all_resolved_addresses(monkeypatch):
    # (Aletheia): two addresses that both stall must cost the cap in total, not the cap per address.
    import socket
    seen = []
    class Sock(socket.socket):
        def connect(self, address):
            seen.append(self.gettimeout())
            time.sleep(0.3 if len(seen) == 1 else self.gettimeout())   # the first address burns 0.3 s of the cap
            raise TimeoutError("timed out")
    monkeypatch.setattr(socket, "socket", Sock)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))] * 2)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        claim_payout._connect("validator.invalid", 0.8)
    assert time.monotonic() - started < 1.2
    assert len(seen) == 2 and seen[1] < seen[0] and seen[0] <= 0.8


def test_a_block_far_beyond_the_window_reads_no_blocks(monkeypatch):
    reads = _fake(monkeypatch, processed_by_call=[111744984 + claim_payout.WINDOW_BLOCKS + 41], blocks={})
    assert claim_payout.payout_pass("player0006", 111744984, "205.585") == {"payout": None, "final": True}
    assert reads == ["/status"]
