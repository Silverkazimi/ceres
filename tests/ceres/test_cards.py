""": quick capture's complete collection must reach the idle picker."""
from collections import Counter
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import pytest

from ceres import capture
from ceres.board import build_idle_cards, project_board
from praetoria.api import SplinterlandsClient
from praetoria.land_analysis import LandClient, analyze_bundle
from praetoria.transport import ResponseData

FIXTURE = Path(__file__).parents[1] / 'fixtures' / 'land' / 'ir9671' / 'live-shape.json'


@pytest.fixture
def evidence():
    return json.loads(FIXTURE.read_text())


@pytest.fixture
def report(evidence):
    return analyze_bundle(
        evidence['player'], evidence['bundle'], {}, collection_payload=evidence['collection'],
        as_of=datetime.fromisoformat(evidence['as_of']), include_asset_ids=True,
    )


def test_quick_collection_reaches_expanded_and_lean_board(evidence, report):
    details = {d['id']: d for d in evidence['details']}
    assert report['coverage']['assets']['complete'] is False
    assert report['coverage']['collection']['complete'] is True
    idle, loaded = build_idle_cards(report, details, load_pool=False)
    assert loaded is True
    assert len(idle) == 2  # one never staked, one whose cooldown has ended
    assert {c['bucket'] for c in idle} == {'unstaked_apparent', 'stake_expired_or_historical'}
    assert all(c['available'] for c in idle)
    assert not {c['asset_ref'] for c in idle} & {w['asset_ref'] for w in report['workers']}
    for lean in (False, True):
        board = project_board(report, details, lean=lean)
        assert board['idle_cards_loaded'] is True
        assert board['totals']['idle_cards_count'] == 2
        assert len(board['idle_cards']) == (0 if lean else 2)


def test_worksite_name_does_not_gate_collection(evidence, report):
    for plot in report['plots']:
        plot['facts']['worksite_type'] = ''
    assert len(build_idle_cards(report, {}, load_pool=False)[0]) == 2


@pytest.mark.parametrize('assets_complete', [False, True])
def test_explicit_incomplete_collection_never_claims_loaded(report, assets_complete):
    report['coverage']['assets']['complete'] = assets_complete
    report['coverage']['collection']['complete'] = False
    assert build_idle_cards(report, {}, load_pool=False) == ([], False)


def test_missing_collection_stays_unloaded_even_after_all_asset_reads(evidence):
    report = analyze_bundle(evidence['player'], evidence['bundle'], evidence['assets'])
    assert report['coverage']['assets']['complete'] is True
    assert build_idle_cards(report, {}, load_pool=False) == ([], False)


@pytest.mark.parametrize('assets_complete', [False, True])
def test_legacy_coverage_keeps_old_gate(report, assets_complete):
    del report['coverage']['collection']
    report['coverage']['assets']['complete'] = assets_complete
    idle, loaded = build_idle_cards(report, {}, load_pool=False)
    assert loaded is assets_complete
    assert len(idle) == (2 if assets_complete else 0)


@pytest.mark.parametrize('cards', [None, {}, 'invalid'])
def test_complete_flag_without_card_array_is_not_loaded(report, cards):
    report['cards'] = cards
    assert build_idle_cards(report, {}, load_pool=False) == ([], False)


def test_empty_successful_collection_is_loaded(report):
    report['cards'] = []
    assert build_idle_cards(report, {}, load_pool=False) == ([], True)


def test_lazy_picker_loads_sidecar_without_assets(report, tmp_path):
    path = tmp_path / 'cards.json'
    capture._write_card_pool(report, path)
    lazy = deepcopy(report)
    del lazy['cards']
    lazy['_cards_sidecar_path'] = str(path)
    lazy['card_pool'] = {'fetched_at': report['coverage']['collection']['fetched_at']}
    idle, loaded = build_idle_cards(lazy, {})
    assert loaded is True
    assert len(idle) == 2
    path.unlink()
    assert build_idle_cards(lazy, {}) == ([], False)


def test_collection_and_assets_worker_joins_match_live_staking(evidence, report):
    counts = Counter(w['stake_ref_uid'] for w in report['workers'])
    assert sorted(counts.values()) == [1, 6]
    for stake in evidence['bundle']['data']['staking_details']:
        assert counts[stake['deed_uid']] == stake['worker_count']
        assert len(evidence['assets'][stake['deed_uid']]['cards']) == stake['worker_count']
    enriched = analyze_bundle(
        evidence['player'], evidence['bundle'], evidence['assets'],
        collection_payload=evidence['collection'], as_of=datetime.fromisoformat(evidence['as_of']),
    )
    assert {w['asset_ref'] for w in enriched['workers']} == {w['asset_ref'] for w in report['workers']}
    assert sum(float(p['staking_facts']['total_harvest_pp']) > 0 for p in enriched['plots']) == 1
    assert all(a['source'] == 'land assets' for a in enriched['assignments'])


def test_existing_clients_accept_real_endpoint_shapes(evidence):
    class Transport:
        def get_json(self, url):
            if '/cards/collection/' in url:
                payload = evidence['collection']
            elif '/land/deeds?' in url:
                payload = evidence['bundle']
            else:
                uid = url.split('/deeds/')[1].split('/')[0]
                payload = {'status': 'success', 'data': evidence['assets'][uid]}
            return ResponseData(payload, evidence['as_of'], 1)

    transport = Transport()
    cards = SplinterlandsClient(transport=transport).collection(evidence['player'], narrow=True)
    assert len(cards.data['cards']) == 11
    client = LandClient(transport=transport)
    assert len(client.bundle(evidence['player']).data['data']['deeds']) == 3
    for uid, assets in evidence['assets'].items():
        assert client.assets(uid).data['data'] == assets


def test_saved_board_artifact_keeps_picker_ready_after_plot_refresh(report, evidence, tmp_path, monkeypatch):
    from ceres import board_artifact

    # The fixture account pseudonym is not a valid login name; publication uses one.
    report['query']['player'] = 'sample01'
    details = {d['id']: d for d in evidence['details']}
    monkeypatch.setattr('ceres.board.load_details_by_id', lambda: details)
    monkeypatch.setattr(board_artifact, 'details_identity', lambda: (None, None))
    path = tmp_path / 'land-sample01-latest.json'
    capture._save_snapshot_and_refresh_cache(report, path)

    def published_board():
        identity = board_artifact.read_identity(tmp_path, 'sample01')
        return json.loads(board_artifact.artifact_path(tmp_path, 'sample01', identity.token).read_text())

    board = published_board()
    assert board['idle_cards_loaded'] is True
    assert board['totals']['idle_cards_count'] == 2
    assert board['idle_cards'] == []  # full collection never goes into the lean artifact
    snapshot = json.loads(path.read_text())
    assert 'cards' not in snapshot  # keep the split snapshot/pool storage contract
    capture._save_snapshot_and_refresh_cache(snapshot, path, pool_may_have_changed=False)
    assert published_board()['idle_cards_loaded'] is True
    assert published_board()['totals']['idle_cards_count'] == 2

    (tmp_path / 'land-sample01-cards-latest.json').unlink()
    capture._save_snapshot_and_refresh_cache(snapshot, path, pool_may_have_changed=False)
    assert published_board()['idle_cards_loaded'] is False
