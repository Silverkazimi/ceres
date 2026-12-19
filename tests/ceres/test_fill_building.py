from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from ceres import fill_building, fill_plot
from ceres.candidates import CandidateRow
from ceres.land199_buildings import building_projection


@pytest.mark.parametrize(("points", "count", "target", "expected"), [
    ([100] * 50 + [1000] * 50, 50, 5000, [100] * 50),
    ([100] * 50 + [1000] * 50, 50, 4900, [100] * 50),
    ([100, 200, 300, 400, 900], 2, 600, [200, 400]),
    ([100, 200, 300, 400, 900], 2, 2000, [400, 900]),
    ([100, 200], 4, 1000, [100, 200]),
    ([100, 200], 0, 1000, []),
])
def test_fills_seats_with_the_lowest_viable_pp_tier(points, count, target, expected):
    indices = fill_building._choose_worker_indices(points, count, target)
    assert [points[i] for i in indices] == expected


@pytest.mark.parametrize("extra_land_cards", [False, True])
@pytest.mark.parametrize("summoners", [False, True])
def test_building_proposal_keeps_foreman_fills_50_slots_and_reprices(monkeypatch, extra_land_cards, summoners):
    monkeypatch.setenv("CERES_LAND199", "1")
    foreman = {"asset_ref": "foreman", "name": "Foreman", "bcx": 1, "bcx_max": 20,
               "is_ability_holder": True, "level": 1, "land_base_pp": 100}
    resident = {"asset_ref": "foreman", "name": "Foreman", "base": 100, "level": 1, "slot": 1}
    plot = SimpleNamespace(cards=[resident], base_cap=100000, terrain=lambda *_args: 0.0)
    report = {
        "generated_at": "stamp", "workers": [foreman], "bonus_assets": [],
        "plots": [{"deed_uid": "plot", "facts": {"building_type": "Mill", "building_level": 5},
                   "staking_facts": {"max_workers_allowed": 50, "is_energized": True}}],
    }

    def candidate(ref, pp, is_land=False, card_type="Monster"):
        card = SimpleNamespace(asset_ref=ref, name=ref, card_detail_id=124 if is_land else 123, level=1,
                               base=pp, color="Gray", secondary_color=None)
        facts = {"asset_ref": ref, "bcx": 1, "bcx_max": 25, "is_ability_holder": is_land, "land_base_pp": pp}
        return CandidateRow(card, {"type": card_type}, facts, "unstaked_apparent", "STK-LND-WKR", {"ready": True})

    candidates = [candidate(f"low-{i}", 100) for i in range(49)]
    candidates.extend(candidate(f"strong-{i}", 5000) for i in range(55))
    candidates.append(candidate("extra-land", 100, is_land=True))
    candidates.append(candidate("cheap-summoner", 100, card_type="Summoner"))
    report["cards"] = [{"asset_ref": row.card.asset_ref, "facts": row.facts} for row in candidates]
    monkeypatch.setattr(fill_building, "_eligible_card_rows_cached", lambda *_args: (candidates, {}))
    monkeypatch.setattr(fill_building, "_foreman_record", lambda record, *_args: record)
    monkeypatch.setattr(fill_building, "land_ability_row", lambda detail_id, *_args: ["ability"] if detail_id == 124 else None)
    monkeypatch.setattr(fill_building, "serialize_candidate", lambda row, _plots: {
        "asset_ref": row.card.asset_ref, "name": row.card.name, "base_pp": row.card.base,
    })
    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_args: {"plot": plot})
    monkeypatch.setattr(fill_plot, "_priced", lambda *_args: 0.0)
    monkeypatch.setattr(fill_plot, "rank_candidates", lambda *_args, **_kwargs: {"total": 0, "candidates": []})
    settings = fill_plot.clean_settings({"fill_all_workers": True, "min_pp": 100, "max_pp": 5000,
                                        "min_gain": 500, "extra_land_cards": extra_land_cards, "summoners": summoners})
    proposal = fill_plot.propose_fill(report, "plot", player="owner", now=datetime.now(timezone.utc),
                                     settings=settings, planned_moves=[], details_by_id={})

    assert proposal["building_fill"]["foreman"] == "Foreman"
    assert proposal["building_fill"]["slots_filled"] == 50
    assert proposal["base_cap"] == 5000
    assert proposal["building_fill"]["base_pp_used"] == 5000
    assert {move["candidate"]["base_pp"] for move in proposal["moves"]} == {100}
    assert ("extra-land" in {move["asset_ref"] for move in proposal["moves"]}) is extra_land_cards
    assert ("cheap-summoner" in {move["asset_ref"] for move in proposal["moves"]}) is summoners
    assert [move["slot_index"] for move in proposal["moves"]] == list(range(1, 50))

    kept = proposal["moves"][:-1]
    repriced = fill_plot.price_fill(report, "plot", planned_moves=[], moves=kept,
                                    details_by_id={}, fill_all_workers=True)
    assert repriced["empty_slots_left"] == 1
    assert repriced["building_fill"]["base_pp_used"] == 4900


@pytest.mark.parametrize("extra_land_cards", [False, True])
def test_standard_building_fill_requires_opt_in_for_a_second_land_card(monkeypatch, extra_land_cards):
    monkeypatch.setenv("CERES_LAND199", "1")
    current = {"asset_ref": "land-1", "name": "Same name", "base": 100, "slot": 1}
    plot = SimpleNamespace(cards=[current], base_cap=20000, terrain=lambda *_args: 0.0)
    report = {"plots": [{"deed_uid": "plot", "facts": {"building_type": "Mill", "building_level": 1}}],
              "bonus_assets": []}
    extra = {"asset_ref": "land-2", "name": "Same name", "base_pp": 100, "splinter": "fire",
             "land_abilities": ["ability"], "cooldown": {"ready": True}}

    def ranked(_report, _deed, group, **kwargs):
        if group == "worker":
            assert kwargs["card_types"] == frozenset({"summoner"})
        available = group == "worker" and extra["asset_ref"] not in kwargs.get("reserved_asset_refs", ())
        return {"total": int(available), "candidates": [extra] if available else []}

    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_args: {"plot": plot})
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, *_args: float(len(moves)))
    monkeypatch.setattr(fill_plot, "building_land_refs", lambda *_args: {"land-1"})
    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    proposal = fill_plot.propose_fill(report, "plot", player="owner", details_by_id={}, planned_moves=[],
                                     settings=fill_plot.clean_settings({"extra_land_cards": extra_land_cards, "monsters": False}))
    assert ("land-2" in {move["asset_ref"] for move in proposal["moves"]}) is extra_land_cards


def test_building_projection_identifies_the_actual_foreman_among_identical_cards():
    cards = [
        {"asset_ref": ref, "name": "Same name", "slot": slot, "bcx": bcx, "bcx_max": 10, "is_ability_holder": True}
        for ref, slot, bcx in [("weaker", 1, 1), ("foreman", 2, 4)]
    ]
    with_foreman = building_projection("Mill", 1, "plains", cards)
    assert with_foreman["foreman_asset_ref"] == "foreman"
    assert with_foreman["cap"] == 20000
    missing = building_projection("Mill", 1, "plains", [])
    assert missing["foreman_asset_ref"] is None
    assert missing["pp_per_hour"] == 0
