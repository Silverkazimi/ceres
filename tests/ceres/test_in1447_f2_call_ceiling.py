"""IN-1447-F2 (review IN-1447-REV finding 1): after upstream's 20-id limit (IN-1447, 1.3.17) a block of 100 prints costs up to
five grouped calls per foil class instead of one, so the old PAGE_CALL_BUDGET = 150 (sized for 100-id calls, checked only
between blocks) stopped a sparse filter after fewer blocks, and one Maxed read could pass it (106 calls, then a second block).

These tests run read_market against a synthetic upstream (no live network) that enforces the real 20-id limit:
- a sparse filter (no listing passes) reads every print block whose worst case fits under the ceiling (IN-1447-F3: 13 of
  MAX_PAGE_BLOCKS at the measured ceiling of 220, as 1.3.17; the 100-id design read 15);
- the upstream GETs of one read never pass the hard ceiling, also when the ceiling falls inside a block."""

from __future__ import annotations

import urllib.parse

import pytest

from ceres import card_market
from ceres.card_market import MarketCache, normalise_print, read_market

N_PRINTS = 1700
FOILS = (0, 1, 2, 3, 4)


def _market(rows_per_print: int):
    """Chaos prints (edition 7) over every foil class; every listing is a 1-CC copy, so a high Min PP and Maxed find nothing."""
    details: dict[int, dict] = {}
    grouped: list[dict] = []
    listings: dict[tuple, list[dict]] = {}
    market_id = 0
    for n in range(N_PRINTS):
        card_id = 7001 + n
        foil = FOILS[n % len(FOILS)]
        rarity = 1 + n % 4
        details[card_id] = {"id": card_id, "name": f"Card {card_id}", "rarity": rarity, "tier": 7, "editions": "7", "color": "Red",
                            "secondary_color": None, "no_pp": False, "type": "Monster"}
        rows = []
        for k in range(rows_per_print):
            market_id += 1
            price = round(0.01 * (1 + n % 47) * (1 + k), 4)  # 47: every block mixes all five foil classes, as on the real market
            rows.append({"market_id": f"{market_id:040x}-0", "card_id": f"C-TESTUID{market_id:06d}", "card_detail_id": card_id,
                         "edition": 7, "foil": foil, "bcx": 1, "level": 1, "buy_price": price, "price_bcx": price, "currency": "USD",
                         "land_base_pp": "1.000", "seller": "seller", "type": "SELL"})
        listings[(card_id, foil, 7)] = rows
        grouped.append({"card_detail_id": card_id, "gold": foil in (1, 2), "foil": foil, "edition": 7, "qty": len(rows), "level": 1,
                        "low_price": rows[0]["buy_price"], "low_price_bcx": rows[0]["price_bcx"]})
    return details, grouped, listings


def _getter(grouped, listings, sent: list[str], max_ids: int = 20):
    """A fake api.splinterlands.com: HTTP 400 above `max_ids` card ids per grouped call, as upstream since 2026-11."""
    def get(url: str):
        parsed = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(parsed.query)
        sent.append(parsed.path)
        if parsed.path == "/market/for_sale_grouped":
            return grouped
        if parsed.path == "/settings":
            return {"dec_price": 0.0005}
        if parsed.path == "/market/market_query_grouped":
            ids = [int(i) for i in query["card_ids"][0].split(",")]
            if len(ids) > max_ids:
                raise RuntimeError("HTTP 400 from Splinterlands API: Card ids must contain at most 20 positive integers.")
            foil, limit = int(query["foil"][0]), min(int(query["limit"][0]), card_market.GROUPED_ROWS_CAP)
            return [{"card_detail_id": i, "foil": foil, "result": listings.get((i, foil, 7), [])[:limit]} for i in ids]
        if parsed.path == "/market/market_query_by_card":
            key = (int(query["card_detail_id"][0]), int(query["foil"][0]), int(query["edition"][0]))
            return listings.get(key, [])[:min(int(query["limit"][0]), 60)]
        raise AssertionError(parsed.path)
    return get


SPARSE = {"min_pp": "1000"}  # every print can reach it at max level, no 1-CC listing does


def _in_scope(details, grouped, filters, maxed=False) -> int:
    f = {**filters, "maxed": maxed}
    return sum(1 for p in (normalise_print(r, details) for r in grouped) if p and card_market.print_matches(p, f))


def test_sparse_filter_reads_as_deep_as_the_ceiling_allows(monkeypatch):
    details, grouped, listings = _market(rows_per_print=3)
    depth = card_market.MAX_PAGE_BLOCKS * card_market.MAX_PRINTS
    assert _in_scope(details, grouped, SPARSE) > depth  # the filter has more prints in scope than one page may read

    # the 100-id design (upstream accepting 100 ids, as until 2026-11): this read stayed under its 150-call budget, so it
    # read MAX_PAGE_BLOCKS blocks
    with monkeypatch.context() as m:
        m.setattr(card_market, "IDS_PER_CALL", 100)
        old_sent: list[str] = []
        old = read_market(details, SPARSE, sort="price", getter=_getter(grouped, listings, old_sent, max_ids=100), cache=MarketCache())
    assert old["count"] == 0 and old["prints_read"] == depth and len(old_sent) < 150

    sent: list[str] = []
    cache = MarketCache()
    body = read_market(details, SPARSE, sort="price", getter=_getter(grouped, listings, sent), cache=cache)
    assert body["count"] == 0 and body["skipped"] == 0
    assert len(sent) <= card_market.PAGE_CALL_CEILING
    # IN-1447-F3: with the ceiling set from measurement (220, not 290) it reads every block whose worst case fits, and stops
    # only at MAX_PAGE_BLOCKS or when one more whole block would not fit; never in the middle of a block
    end = body["prints_read"]
    assert end % card_market.MAX_PRINTS == 0 and end >= 13 * card_market.MAX_PRINTS  # as deep as 1.3.17 (13 blocks)
    ranked = card_market.rank_prints([p for p in (normalise_print(r, details) for r in grouped) if p], {**SPARSE, "maxed": False}, "price")
    if end < depth:
        worst = card_market.block_worst_case(ranked[end:end + card_market.MAX_PRINTS], {**SPARSE, "maxed": False}, "price", False,
                                             cache, card_market.PAGE_DEEP_BUDGET - body["deep_reads"])
        assert len(sent) + worst > card_market.PAGE_CALL_CEILING


def test_maxed_read_never_passes_its_call_ceiling(monkeypatch):
    # every print's grouped answer comes back full (10 rows), so Maxed reads each one in depth: about 105 GETs per block
    details, grouped, listings = _market(rows_per_print=12)
    monkeypatch.setattr(card_market, "PAGE_CALL_CEILING", 150, raising=False)
    monkeypatch.setattr(card_market, "PAGE_CALL_BUDGET", 150, raising=False)  # the name of the budget until 1.3.17
    sent: list[str] = []
    body = read_market(details, {}, sort="cost_per_pp", maxed=True, getter=_getter(grouped, listings, sent), cache=MarketCache())
    assert len(sent) <= 150
    assert body["count"] == 0 and body["deep_failed"] == 0 and body["uncertain"] == 0
    assert body["prints_read"] == card_market.MAX_PRINTS  # a second block was not started: it could not fit


def test_ceiling_holds_inside_a_block(monkeypatch):
    # a ceiling below one block's cost: the block still answers, the deep reads past the ceiling are not sent and the prints
    # are counted uncertain (never shown from their 10 grouped rows, never reported as failed)
    details, grouped, listings = _market(rows_per_print=12)
    monkeypatch.setattr(card_market, "PAGE_CALL_CEILING", 40, raising=False)
    sent: list[str] = []
    body = read_market(details, {}, sort="cost_per_pp", maxed=True, getter=_getter(grouped, listings, sent), cache=MarketCache())
    assert len(sent) == 40
    assert body["deep_failed"] == 0 and body["uncertain"] > 0 and body["count"] == 0
    assert body["prints_read"] == card_market.MAX_PRINTS


@pytest.mark.parametrize("sort", card_market.SORTS)
@pytest.mark.parametrize("filters,maxed", [({}, False), (SPARSE, False), ({}, True), ({"foil": "1"}, True)])
def test_default_ceiling_holds_for_every_sort(filters, maxed, sort):
    details, grouped, listings = _market(rows_per_print=12)
    sent: list[str] = []
    read_market(details, filters, sort=sort, maxed=maxed, getter=_getter(grouped, listings, sent), cache=MarketCache())
    assert len(sent) <= card_market.PAGE_CALL_CEILING


def test_ceiling_fits_a_full_first_block():
    # the first block is always read: its grouped calls (every foil class, sliced) plus a deep read per print must fit
    worst_grouped = sum(-(-card_market.MAX_PRINTS // len(FOILS) // card_market.IDS_PER_CALL) for _ in FOILS) * 2
    assert card_market.PAGE_CALL_CEILING >= 2 + worst_grouped + card_market.MAX_PRINTS
