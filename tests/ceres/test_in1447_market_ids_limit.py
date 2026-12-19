"""IN-1447: upstream /market/market_query_grouped answers HTTP 400 {"error":"Card ids must contain at most 20 positive
integers."} above 20 card ids; Ceres sent up to 100, so the whole market read failed with 502 on live 1.3.16. Invented ids only."""

from __future__ import annotations

import socket
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from ceres import card_market, routes_market
from ceres.app import create_app
from ceres.card_market import MarketCache, listing_urls
from ceres.config import CeresConfig
from praetoria.errors import UpstreamError
from tests.ceres import test_card_market as base

UPSTREAM_MAX_IDS = 20


def _ids(url: str) -> list[int]:
    return [int(i) for i in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["card_ids"][0].split(",")]


def _picked(n: int, foil: int = 0) -> list[dict]:
    return [{"card_detail_id": 9000 + i, "foil": foil} for i in range(n)]


def test_constant_is_upstream_maximum():
    assert card_market.IDS_PER_CALL <= UPSTREAM_MAX_IDS


@pytest.mark.parametrize("levels", [None, (2, 4), (None, 3)])
def test_listing_urls_at_most_20_ids_each_covering_every_id_once(levels):
    picked = _picked(73) + _picked(41, foil=1)
    urls = listing_urls(picked, 10, levels)
    assert len(urls) == 4 + 3
    for foil, count in ((0, 73), (1, 41)):
        mine = [u for u in urls if urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)["foil"] == [str(foil)]]
        got = [i for u in mine for i in _ids(u)]
        assert all(len(_ids(u)) <= UPSTREAM_MAX_IDS for u in mine)
        assert sorted(got) == sorted(9000 + i for i in range(count))


def test_route_ok_when_upstream_rejects_over_20_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    inner = base._getter()
    # invented prints, so one foil holds 45 card ids (the recorded fixture holds 5)
    first = base.FIXTURE["for_sale_grouped"][0]
    extra = [{**first, "card_detail_id": 9000 + i, "foil": 0, "low_price": 900 + i} for i in range(40)]
    details = {**base.DETAILS, **{9000 + i: dict(next(iter(base.DETAILS.values())), id=9000 + i) for i in range(40)}}
    seen: list[int] = []

    def strict(url: str):
        if urllib.parse.urlsplit(url).path == "/market/market_query_grouped":
            n = len(_ids(url))
            seen.append(n)
            if n > UPSTREAM_MAX_IDS:
                raise UpstreamError("HTTP 400 from Splinterlands API")
        if urllib.parse.urlsplit(url).path == "/market/for_sale_grouped":
            return inner(url) + extra
        return inner(url)

    monkeypatch.setattr(card_market, "_default_get", strict)
    monkeypatch.setattr(card_market, "CACHE", MarketCache())
    monkeypatch.setattr(routes_market, "load_details_by_id", lambda: details)
    client = TestClient(create_app(CeresConfig(root=tmp_path / ".ceres", player="player0006")))
    response = client.get("/api/market?player=player0006")
    assert response.status_code == 200 and response.json()["count"] > 0
    assert seen and max(seen) <= UPSTREAM_MAX_IDS and sum(seen) > UPSTREAM_MAX_IDS
