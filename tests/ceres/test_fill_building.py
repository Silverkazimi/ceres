from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from ceres import fill_building, fill_plot
from ceres.candidates import CandidateRow
from ceres.land199_buildings import building_projection, project_staged_building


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


def test_combined_terrain_uses_boosted_first_without_sacrificing_the_cap():
    points = {"boost-low": 1100, "neutral-low": 1300, "boost-mid": 1600,
              "neutral-high": 2100, "boost-high": 2200, "other": 2500}
    boosted = {"boost-low", "boost-mid", "boost-high"}
    neutral = {"neutral-low", "neutral-high"}
    choose = fill_building._choose_preferred_workers
    assert choose(points, boosted, neutral, 3, 5600) == ["boost-mid", "boost-high", "neutral-high"]
    assert choose(points, boosted, neutral, 3, 4900) == ["boost-low", "boost-mid", "boost-high"]
    assert choose(points, boosted, neutral, 3, 6800) == ["boost-high", "neutral-high", "other"]
    assert choose(points, boosted, neutral, 3, 8000) == ["boost-mid", "boost-high", "neutral-high"]
    assert choose(points, boosted, neutral, 6, 8000)[-1] == "other"


@pytest.mark.parametrize("extra_land_cards", [False, True])
@pytest.mark.parametrize("summoners", [False, True])
@pytest.mark.parametrize(("name", "level", "staged"), [("Mill", 5, False), ("Sawmill", 1, False), ("Sawmill", 1, True)])
def test_building_proposal_keeps_foreman_fills_every_slot_and_reprices(monkeypatch, extra_land_cards, summoners, name, level, staged):
    monkeypatch.setenv("CERES_LAND199", "1")
    slots = level * 10
    foreman = {"asset_ref": "foreman", "name": "Foreman", "bcx": 1, "bcx_max": 1000 // slots,
               "is_ability_holder": True, "level": 1, "land_base_pp": 100}
    resident = {"asset_ref": "foreman", "name": "Foreman", "base": 100, "level": 1, "slot": 1}
    plot = SimpleNamespace(cards=[resident], base_cap=100000, terrain=lambda *_args: 0.0)
    report = {
        "generated_at": "stamp", "workers": [foreman], "bonus_assets": [],
        "plots": [{"deed_uid": "plot", "facts": ({"worksite_type": "Ore Mine"} if staged else {"building_type": name, "building_level": level}),
                   "staking_facts": {"max_workers_allowed": 5 if staged else slots, "is_energized": True}}],
    }

    if staged:
        before = report
        report = project_staged_building(report, "plot", "sawmill:1")
        assert before["plots"][0]["facts"]["worksite_type"] == "Ore Mine"
        assert report["workers"] is before["workers"]

    def candidate(ref, pp, is_land=False, card_type="Monster"):
        card = SimpleNamespace(asset_ref=ref, name=ref, card_detail_id=124 if is_land else 123, level=1,
                               base=pp, color="Gray", secondary_color=None)
        facts = {"asset_ref": ref, "bcx": 1, "bcx_max": 1000 // slots + 5, "is_ability_holder": is_land, "land_base_pp": pp}
        return CandidateRow(card, {"type": card_type}, facts, "unstaked_apparent", "STK-LND-WKR", {"ready": True})

    candidates = [candidate(f"low-{i}", 100) for i in range(slots - 1)]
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
    assert proposal["building_fill"]["slots_filled"] == slots
    assert proposal["base_cap"] == slots * 100
    assert proposal["building_fill"]["base_pp_used"] == slots * 100
    assert {move["candidate"]["base_pp"] for move in proposal["moves"]} == {100}
    assert ("extra-land" in {move["asset_ref"] for move in proposal["moves"]}) is extra_land_cards
    assert ("cheap-summoner" in {move["asset_ref"] for move in proposal["moves"]}) is summoners
    assert [move["slot_index"] for move in proposal["moves"]] == list(range(1, slots))

    kept = proposal["moves"][:-1]
    repriced = fill_plot.price_fill(report, "plot", planned_moves=[], moves=kept,
                                    details_by_id={}, fill_all_workers=True)
    assert repriced["empty_slots_left"] == 1
    assert repriced["building_fill"]["base_pp_used"] == (slots - 1) * 100


@pytest.mark.parametrize(("only_bonus", "allow_penalty", "neutrals", "base_used", "uses_penalty", "neutral_only", "selected"), [
    (True, False, True, 12250, False, False, None),
    (False, False, True, 20000, False, False, None),
    (False, True, True, 20000, False, False, None),
    (False, False, False, 12250, False, False, None),
    (False, True, False, 20000, True, False, None),
    (False, True, True, 20000, False, True, None),
    (False, True, False, 2000, False, True, None),
    (False, True, True, 12250, False, False, "water"),
])
def test_fill_all_respects_terrain_eligibility(
    monkeypatch, only_bonus, allow_penalty, neutrals, base_used, uses_penalty, neutral_only, selected,
):
    monkeypatch.setenv("CERES_LAND199", "1")
    foreman = {"asset_ref": "foreman", "name": "Foreman", "bcx": 1, "bcx_max": 5,
               "is_ability_holder": True, "base": 2000, "level": 1, "slot": 1}
    terrain = {"Blue": 0.1, "Gray": 0.0, "Red": -0.5}
    plot = SimpleNamespace(cards=[foreman], base_cap=20000, terrain=lambda color, *_: terrain.get(color, 0.0))
    report = {"plots": [{"deed_uid": "plot", "facts": {"building_type": "Sawmill", "building_level": 1},
                         "staking_facts": {"max_workers_allowed": 10, "is_energized": True}}],
              "workers": [foreman], "bonus_assets": []}
    pools = {"boosted": [1125] * 8 + [1250], "penalty": [2500] * 9}
    if neutrals:
        pools["neutral"] = [2000] * 9
    if neutral_only:
        pools["other"] = [2100] * 9
        pools["excluded-edition"] = [2400] * 9
    candidates = []
    for group, values in pools.items():
        color = {"boosted": "Blue", "neutral": "Gray", "penalty": "Red", "other": "Green", "excluded-edition": "Gray"}[group]
        for index, value in enumerate(values):
            ref = f"{group}-{index}"
            card = SimpleNamespace(asset_ref=ref, name=ref, card_detail_id=123, level=1,
                                   color=color, secondary_color=None, base=value)
            edition = 13 if group == "excluded-edition" else 12
            candidates.append(CandidateRow(card, {"type": "Monster", "color": color}, {"asset_ref": ref, "edition": edition},
                                           "unstaked_apparent", "STK-LND-WKR", {"ready": True}))
    report["cards"] = [{"asset_ref": row.card.asset_ref, "facts": row.facts} for row in candidates]
    monkeypatch.setattr(fill_building, "_eligible_card_rows_cached", lambda *_: (candidates, {}))
    monkeypatch.setattr(fill_building, "_foreman_record", lambda record, *_: record)
    monkeypatch.setattr(fill_building, "land_ability_row", lambda *_: None)
    monkeypatch.setattr(fill_building, "serialize_candidate", lambda row, _: {
        "asset_ref": row.card.asset_ref, "name": row.card.name, "base_pp": row.card.base,
    })
    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_: {"plot": plot})
    monkeypatch.setattr(fill_plot, "_priced", lambda *_: 0.0)
    monkeypatch.setattr(fill_plot, "rank_candidates", lambda *_, **_opts: {"total": 0, "candidates": []})
    settings = fill_plot.clean_settings({"fill_all_workers": True, "min_pp": 500, "max_pp": 2500,
                                        "terrain_bonus_only": only_bonus, "allow_terrain_penalised": allow_penalty,
                                        "splinter": selected,
                                        "terrain_neutral": neutral_only, "editions": [7, 12] if neutral_only else []})
    proposal = fill_plot.propose_fill(report, "plot", player="owner", now=datetime.now(timezone.utc),
                                     settings=settings, planned_moves=[], details_by_id={})
    assert proposal["building_fill"]["slots_filled"] == (1 if neutral_only and not neutrals else 10)
    if neutral_only:
        assert all(move["asset_ref"].startswith("neutral-") for move in proposal["moves"])
    assert proposal["building_fill"]["base_pp_used"] == base_used
    assert any(move["asset_ref"].startswith("penalty-") for move in proposal["moves"]) is uses_penalty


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


def test_fill_uses_the_card_catalog_name_for_a_staged_foreman(monkeypatch):
    worker = {"asset_ref": "foreman", "card_name": "Toiling Ox", "bcx": 1, "bcx_max": 5,
              "is_ability_holder": True}
    monkeypatch.setattr(fill_building, "_roster_records", lambda *_args: [worker])
    figures = fill_building.building_fill_figures({}, [{"asset_ref": "foreman", "slot": 1, "base": 100}], {}, 10, 20000)
    assert figures["building_fill"]["foreman"] == "Toiling Ox"
    assert figures["base_cap"] == 20000


@pytest.mark.parametrize(("filler_pp", "expected"), [(290, "small-companion"), (120, "large-companion")])
def test_building_companion_uses_the_smallest_card_when_both_rosters_reach_the_cap(monkeypatch, filler_pp, expected):
    resident = {"asset_ref": "foreman", "slot": 1, "base": 100}
    plot = SimpleNamespace(cards=[resident], terrain=lambda *_: 0.0)
    pool = []
    for ref, points, sub_type in [("small-companion", 30, "Gnome"), ("large-companion", 200, "Gnome"),
                                  ("filler", filler_pp, "Dwarf"), ("other-edition", 500, "Gnome")]:
        card = SimpleNamespace(asset_ref=ref, name=ref, card_detail_id=123, level=1,
                               color="Blue", secondary_color=None, base=points)
        pool.append(CandidateRow(card, {"type": "Monster", "sub_type": sub_type},
                                 {"asset_ref": ref, "edition": 7 if ref == "other-edition" else 12},
                                 "unstaked_apparent", "STK-LND-WKR", {"ready": True}))
    monkeypatch.setattr(fill_building, "_eligible_card_rows_cached", lambda *_: (pool, {}))
    monkeypatch.setattr(fill_building, "_roster_records", lambda *_: [])
    monkeypatch.setattr(fill_building, "foreman_cap", lambda *_: (400, resident))
    monkeypatch.setattr(fill_building, "serialize_candidate", lambda row, _: row.card.asset_ref)
    chosen, _ = fill_building.choose_building_workers(
        {"plots": []}, "plot", plots={"plot": plot}, details={}, player="owner", now=datetime.now(timezone.utc),
        settings=fill_plot.clean_settings({"editions": [12]}), occupied={0: "foreman"}, open_slots=[1, 2],
        reserved={"foreman"}, planning=False, level_cap=400, card_types=None, companion_types={"Gnome"},
    )
    assert chosen == [expected, "filler"]
