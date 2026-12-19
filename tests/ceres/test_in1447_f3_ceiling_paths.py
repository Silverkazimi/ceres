"""IN-1447-F3 (review IN-1447-F2REV findings 1 and 2): the call ceiling of one market read holds on every path without ever
raising to the route. At 2840cdd5b the loop re-reading earlier pages' prints and every grouped read raised _CeilingReached:
a Maxed Load more with a cold cache at start=300 or 400 answered 502. Now the read stops sending, counts the prints it could
not read as uncertain and "skipped", and answers 200 with what it read; the page's own first block keeps its worst case.

Synthetic upstream from the F2 tests (20-id limit enforced, no live network)."""

from __future__ import annotations

import socket
import urllib.parse
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ceres import card_market, routes_market
from ceres.app import create_app
from ceres.card_market import MarketCache, normalise_print, rank_prints, read_market
from ceres.config import CeresConfig
from tests.ceres.test_in1447_f2_call_ceiling import _getter, _market
from tests.ceres.test_card_market import FAKE_DOM
from tests.ceres.vm_context import run_in_module_context

DETAILS, GROUPED, LISTINGS = _market(rows_per_print=12)  # every grouped answer full: Maxed reads every print in depth


def _recording(sent: list[str]):
    inner = _getter(GROUPED, LISTINGS, [])

    def get(url: str):
        sent.append(url)
        return inner(url)
    return get


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    sent: list[str] = []
    monkeypatch.setattr(card_market, "_default_get", _recording(sent))
    monkeypatch.setattr(card_market, "CACHE", MarketCache())  # cold cache: the earlier pages' reads have expired
    monkeypatch.setattr(routes_market, "load_details_by_id", lambda: DETAILS)
    test_client = TestClient(create_app(CeresConfig(root=tmp_path / ".ceres", player="player0006")))
    test_client.sent = sent
    return test_client


def _deep_ids(sent: list[str]) -> set[tuple[int, int]]:
    out = set()
    for url in sent:
        parts = urllib.parse.urlsplit(url)
        if parts.path == "/market/market_query_by_card":
            q = urllib.parse.parse_qs(parts.query)
            out.add((int(q["card_detail_id"][0]), int(q["foil"][0])))
    return out


@pytest.mark.parametrize("start", [200, 300, 400])
def test_maxed_load_more_with_a_cold_cache_answers_200(client, start):
    response = client.get(f"/api/market?player=player0006&maxed=1&start={start}")
    assert response.status_code == 200, response.text  # 2840cdd5b: 502 at start=300 and 400
    body = response.json()
    assert len(client.sent) <= card_market.PAGE_CALL_CEILING
    # the earlier pages' prints that did not fit are counted, never hidden
    assert body["skipped"] > 0 and body["uncertain"] >= body["skipped"] and body["deep_failed"] == 0
    # this page's own block was read whole: every one of its prints read in depth
    ranked = rank_prints([p for p in (normalise_print(r, DETAILS) for r in GROUPED) if p], {"maxed": True}, "cost_per_pp", True)
    own = {(p["card_detail_id"], p["foil"]) for p in ranked[start:start + card_market.MAX_PRINTS]}
    assert own <= _deep_ids(client.sent)
    assert body["start"] == start and body["prints_read"] == start + card_market.MAX_PRINTS


def test_a_warm_cache_load_more_skips_nothing(client):
    first = client.get("/api/market?player=player0006&maxed=1").json()
    assert first["skipped"] == 0
    second = client.get(f"/api/market?player=player0006&maxed=1&start={first['next_start']}")
    assert second.status_code == 200 and second.json()["skipped"] == 0  # page 1's reads come from the 60 s cache


def test_a_grouped_read_past_the_ceiling_is_skipped_not_raised(monkeypatch):
    # a ceiling that falls among one block's grouped reads: the read answers, the prints of the reads not sent are skipped
    monkeypatch.setattr(card_market, "PAGE_CALL_CEILING", 4)
    sent: list[str] = []
    body = read_market(DETAILS, {}, sort="price", getter=_recording(sent), cache=MarketCache())
    assert len(sent) == 4
    assert body["skipped"] > 0 and body["uncertain"] >= body["skipped"] and body["deep_failed"] == 0
    # no print of a skipped grouped read is shown as having no listings: none of them has an offer, all are counted
    assert body["skipped"] >= card_market.MAX_PRINTS - 2 * card_market.IDS_PER_CALL


def test_url_prints_names_each_print_of_a_grouped_url():
    urls = card_market.listing_urls([{"card_detail_id": 5, "foil": 1}, {"card_detail_id": 9, "foil": 1}, {"card_detail_id": 5, "foil": 0}])
    assert sorted(k for u in urls for k in card_market._url_prints(u)) == [(5, 0), (5, 1), (9, 1)]


def test_a_read_never_sends_more_calls_than_the_ceiling_and_stops_at_it(monkeypatch):
    # behaviour on the fake upstream (replaces the constant-only check): at the real ceiling, and at a ceiling that falls in
    # the middle of a block, no more GETs reach upstream than the ceiling allows, and a read that hit it sent exactly that many
    for ceiling in (card_market.PAGE_CALL_CEILING, 60):
        monkeypatch.setattr(card_market, "PAGE_CALL_CEILING", ceiling)
        sent: list[str] = []
        body = read_market(DETAILS, {}, sort="cost_per_pp", maxed=True, getter=_recording(sent), cache=MarketCache(), start=300)
        assert len(sent) <= ceiling
        if body["skipped"]:
            assert len(sent) == ceiling  # it stopped issuing at the ceiling, not before


def test_reported_deep_reads_are_the_deep_calls_sent(monkeypatch):
    # cold start=300: skipped deep reads are counted under "skipped" only, "deep_reads" equals the deep calls made
    sent: list[str] = []
    body = read_market(DETAILS, {}, sort="cost_per_pp", maxed=True, getter=_recording(sent), cache=MarketCache(), start=300)
    deep_calls = [u for u in sent if urllib.parse.urlsplit(u).path == "/market/market_query_by_card"]
    assert body["skipped"] > 0
    assert body["deep_reads"] == len(deep_calls) and body["deep_failed"] == 0


def test_the_ceiling_keeps_the_measured_real_reads():
    # f3-report.md: the most GETs a real read made on 2026-11-26 is 204 (Maxed Load more, cold cache); the ceiling keeps it
    # whole and stays well under the 2026-10-15 burst of 285 deep reads that the api answered with 429
    assert 204 < card_market.PAGE_CALL_CEILING < 285


# finding 3: the page says when prints were skipped or not proven best

STATIC = Path(__file__).parents[2] / "ceres" / "static"

NOTE_JS = r"""
const eq = (a, b, what) => { if (a !== b) throw Error(what + ': ' + JSON.stringify(a) + ' != ' + JSON.stringify(b)); };
eq(cmUncertainNote({}), '', 'nothing uncertain: no note');
eq(cmUncertainNote({ uncertain: 0, skipped: 0 }), '', 'zero: no note');
eq(cmUncertainNote({ uncertain: 224, skipped: 0 }), '', 'ordinary uncertain prints (e.g. PP 500-501 by PP): no note');
eq(cmUncertainNote({ uncertain: 1 }), '', 'uncertain without a skipped count: no note');
eq(cmUncertainNote({ uncertain: 1, skipped: 1 }), '<span class="cb-summary-item cb-summary-note cm-uncertain-note">1 print not read (market busy), so cheaper offers may be missing; read again in a minute</span>', 'one skipped print');
eq(cmUncertainNote({ uncertain: 300, skipped: 212 }), '<span class="cb-summary-item cb-summary-note cm-uncertain-note">212 prints not read (market busy), so cheaper offers may be missing; read again in a minute</span>', 'only the skipped are named');
eq(cmUncertainNote({ uncertain: 212, skipped: 212 }), '<span class="cb-summary-item cb-summary-note cm-uncertain-note">212 prints not read (market busy), so cheaper offers may be missing; read again in a minute</span>', 'skipped at the ceiling');
"""

RENDER_JS = r"""
(async () => {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const filters = { q: '', set: '', rarity: '', foil: '', splinter: '', min_pp: '', max_pp: '', maxed: true };
  initMarket({ tileHtml: () => '<article class="cb-tile"></article>', filters: () => filters, player: () => 'player0006', renderCards() {} });
  const plain = globalThis.fetch;
  const answer = (extra) => (url, init) => plain(url, init).then((r) => ({ ...r, json: async () => ({ ...(await r.json()), ...extra }) }));
  globalThis.fetch = window.fetch = answer({ uncertain: 12, skipped: 12 });
  await __els['cb-mode-market'].fire('click');
  await wait(30);
  const box = __els['cm-summary'].innerHTML;
  if (!/12 prints not read \(market busy\)/.test(box) || (box.match(/cm-uncertain-note/g) || []).length !== 1) throw Error('skipped note: ' + box);
  // ordinary uncertain prints (nothing skipped) show no note
  globalThis.fetch = window.fetch = answer({ uncertain: 224, skipped: 0 });
  filters.rarity = 'epic';
  await __els['cm-sort'].fire('change');
  await wait(450);
  if (/cm-uncertain-note/.test(__els['cm-summary'].innerHTML)) throw Error('ordinary uncertain note: ' + __els['cm-summary'].innerHTML);
  // a read with nothing uncertain shows no note
  globalThis.fetch = window.fetch = answer({ uncertain: 0, skipped: 0 });
  filters.rarity = 'rare';
  await __els['cm-sort'].fire('change');
  await wait(450);
  if (/cm-uncertain-note/.test(__els['cm-summary'].innerHTML)) throw Error('note left over: ' + __els['cm-summary'].innerHTML);
})().catch((error) => { console.error(error); process.exit(1); });
"""


def test_uncertain_note_text():
    run_in_module_context(NOTE_JS, entry=STATIC / "card-market.js")


def test_summary_bar_shows_the_note_only_when_prints_are_uncertain():
    run_in_module_context(RENDER_JS, entry=STATIC / "card-market.js", extra_context_js=FAKE_DOM)
