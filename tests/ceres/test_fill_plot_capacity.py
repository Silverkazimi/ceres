from types import SimpleNamespace

import pytest

from ceres import fill_plot


@pytest.mark.parametrize("fill_all_workers", [False, True])
@pytest.mark.parametrize("keep_current,refill_slot", [(False, None), (True, None), (False, 3)])
def test_fill_replaces_out_of_filter_workers_without_disrupting_foreman_or_companion(
    monkeypatch, fill_all_workers, keep_current, refill_slot,
):
    from ceres import fill_building

    report = _first_clear_report()
    row = report["plots"][0]
    row["diagnostics"].clear()
    row["facts"]["worksite_type"] = "Mill"
    row["worksite_facts"] = {"project_type": "building_mill"}
    row["staking_facts"].update(max_workers_allowed=5, worker_count=5, is_power_core_staked=True,
                                total_harvest_pp=5000)
    refs = ("foreman", "companion", "earth-one", "earth-two", "earth-three")
    cards = [{"asset_ref": ref, "slot": i, "card_detail_id": i, "level": 1, "color": "Green", "base": 1000}
             for i, ref in enumerate(refs, 1)]
    plot = SimpleNamespace(cards=cards, base_cap=10000,
                           terrain=lambda color, *_: {"Red": .1}.get(color, 0.0))
    details = {i: {"color": "Green", "type": "Monster"} for i in range(1, 6)}
    details[2]["sub_type"] = "Gnome"
    monkeypatch.setattr(fill_building, "bloodline_holder", lambda card_id, *_: (.1, "Gnome") if card_id == 1 else None)
    monkeypatch.setattr(fill_building, "_roster_records",
                        lambda *_: [{"asset_ref": "foreman", "is_ability_holder": True, "bcx": 1, "bcx_max": 1}])
    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "building_limits", lambda *_: (5, 10000))
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, *_: 5000 - 750 * len(moves))

    def ranked(_report, _deed, group, **options):
        cards = [("boosted", "fire"), ("neutral", "neutral")] if group == "worker" else []
        candidates = [
            {"asset_ref": ref, "name": ref, "splinter": splinter, "base_pp": 250, "cooldown": {"ready": True}}
            for ref, splinter in cards
            if ref not in options["reserved_asset_refs"] and (options.get("terrain_mode") != "boosted" or splinter == "fire")
        ]
        return {"total": len(candidates), "candidates": candidates}

    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    settings = fill_plot.clean_settings({"splinter": "fire,neutral", "keep_current": keep_current,
                                         "fill_all_workers": fill_all_workers, "runis": False, "totems": False,
                                         "titles": False, "power_cores": False})
    plan = fill_plot.propose_fill(report, "plot-1", player="owner", settings=settings,
                                 planned_moves=[], details_by_id=details, refill_slot=refill_slot)
    expected = [("replace", "earth-one", "boosted"), ("replace", "earth-two", "neutral")]
    if keep_current:
        expected = []
    elif refill_slot is not None:
        expected = [("replace", "earth-two", "boosted")]
    assert [(move["action"], move["evict_asset_ref"], move["asset_ref"]) for move in plan["moves"]] == expected
    assert plan["gain"] == -750 * len(expected)


@pytest.mark.parametrize("choices,expected", [
    ([400, 700, 810, 1600], 700),
    ([400, 810, 1000, 1600], 810),
    ([400, 1300, 1600], 400),
])
def test_fill_prefers_exact_cap_or_smallest_allowed_overage(monkeypatch, choices, expected):
    report = _first_clear_report()
    row = report["plots"][0]
    row["diagnostics"].clear()
    row["facts"]["worksite_type"] = "Grain Farm"
    row["worksite_facts"] = {"project_type": "worksite_grain"}
    row["staking_facts"].update(max_workers_allowed=5, worker_count=4, is_power_core_staked=True,
                                total_harvest_pp=9300)
    cards = [{"asset_ref": f"resident-{slot}", "slot": slot, "color": "Gray", "base": 2325}
             for slot in range(1, 5)]
    plot = SimpleNamespace(cards=cards, base_cap=10000, terrain=lambda *_: 0.0)

    def ranked(_report, _deed, group, **options):
        cards = [{"asset_ref": str(base), "name": str(base), "base_pp": base, "splinter": "neutral",
                  "cooldown": {"ready": True}} for base in reversed(choices)
                 if group == "worker" and base <= options["max_pp"]]
        return {"total": len(cards), "candidates": cards}

    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, *_: min(
        10000, 9300 + sum(int(move["asset_ref"]) for move in moves)))
    settings = fill_plot.clean_settings({"keep_current": True, "runis": False, "totems": False,
                                         "titles": False, "power_cores": False})
    plan = fill_plot.propose_fill(report, "plot-1", player="owner", settings=settings,
                                 planned_moves=[], details_by_id={})
    assert [move["candidate"]["base_pp"] for move in plan["moves"]] == [expected]
    assert plan["base_after"] == 9300 + expected


def test_fill_plot_visits_four_powered_slots_before_unpowered_fifth(monkeypatch):
    plot = SimpleNamespace(cards=[], base_cap=100000, terrain=lambda _color, _secondary=None: 0.0)
    report = {
        "generated_at": "2026-09-15T00:00:00Z",
        "plots": [{
            "deed_uid": "plot-1",
            "facts": {"worksite_type": "Grain Farm"},
            "worksite_facts": {"project_type": "worksite_grain"},
            "staking_facts": {
                "max_workers_allowed": 4,
                "worker_count": 1,
                "is_power_core_staked": False,
                "is_energized": False,
                "is_runi_staked": True,
                "total_harvest_pp": 0,
            },
        }],
        "bonus_assets": [],
    }
    visited = []

    def ranked(_report, _deed_uid, group_id, **kwargs):
        if group_id != "worker":
            return {"total": 0, "candidates": []}
        slot = kwargs["slot"]
        visited.append(slot)
        return {
            "total": 1,
            "candidates": [{
                "asset_ref": f"worker-{slot}", "name": f"Worker {slot}",
                "base_pp": 1000, "terrain_boost": 0, "splinter": "fire",
                "cooldown": {"ready": True},
            }],
        }

    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_args, **_kwargs: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, _details, _plots: float(len(moves)))
    result = fill_plot.propose_fill(
        report,
        "plot-1",
        player="player0006",
        settings=fill_plot.clean_settings({
            "workers": True, "land_cards": False, "runis": False, "totems": False,
            "titles": False, "power_cores": False, "keep_current": True,
        }),
        planned_moves=[],
        details_by_id={},
    )

    assert visited[:5] == [0, 1, 2, 3, 4]
    assert result["worker_capacity"] == 5
    assert [move["slot_index"] for move in result["moves"]] == [0, 1, 2, 3, 4]


def _first_clear_report() -> dict:
    return {
        "generated_at": "2026-09-15T00:00:00Z",
        "plots": [{
            "deed_uid": "plot-1",
            "facts": {"plot": "1-1-1", "rarity": "common", "status": "natural", "resource": "grain", "territory": "T"},
            "staking_facts": {
                "max_workers_allowed": 0, "worker_count": 0, "is_power_core_staked": False,
                "is_energized": False, "is_runi_staked": False, "total_harvest_pp": 0,
                "total_base_pp_cap": 100000,
            },
            "diagnostics": [{"type": "no_worksite"}],
        }],
        "bonus_assets": [],
    }


@pytest.mark.parametrize("refill_slot", [None, 3])
def test_fill_chooses_one_companion_and_refill_searches_only_the_requested_slot(monkeypatch, refill_slot):
    report = _first_clear_report()
    row = report["plots"][0]
    row["diagnostics"].clear()
    row["worksite_facts"] = {"project_type": "worksite_grain"}
    row["staking_facts"].update(max_workers_allowed=5, is_power_core_staked=True)
    holder = {"asset_ref": "holder", "slot": 1, "base": 400, "card_detail_id": 1, "level": 1}
    plot = SimpleNamespace(cards=[holder], base_cap=100000, terrain=lambda *_: 0.0)
    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "unpaired_staked_bloodlines", lambda *_: {"Gnome": {"holder"}})
    planned = [{"group_id": "worker", "slot_index": 1, "action": "stake", "asset_ref": "fixed"}] if refill_slot else []
    cards = [("weak-match", "Gnome", 100), ("best-match", "Gnome", 300),
             ("ordinary-a", "Dwarf", 900), ("ordinary-b", "Dwarf", 800), ("ordinary-c", "Dwarf", 700)]
    scores = {ref: pp for ref, _, pp in cards}
    visits = []

    def ranked(_report, _deed, group, **kwargs):
        if group != "worker":
            assert refill_slot is None
            return {"total": 0, "candidates": []}
        sub_types = kwargs.get("bloodline_sub_types")
        visits.append((kwargs["slot"], sub_types))
        assert kwargs["edition"] == frozenset({12})
        if refill_slot is not None:
            assert "fixed" in kwargs["reserved_asset_refs"]
        matches = [{"asset_ref": ref, "name": ref, "sub_type": species, "base_pp": pp,
                    "splinter": "fire", "cooldown": {"ready": True}}
                   for ref, species, pp in cards if ref not in kwargs["reserved_asset_refs"]
                   and (not sub_types or species in sub_types)]
        return {"total": len(matches), "candidates": matches}

    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, *_: sum(scores.get(move["asset_ref"], 0) for move in moves))
    settings = fill_plot.clean_settings({"one_companion": True, "editions": [12], "land_cards": False,
                                         "runis": False, "totems": False, "titles": False, "power_cores": False})
    proposal = fill_plot.propose_fill(report, "plot-1", player="owner", settings=settings,
                                     planned_moves=planned, details_by_id={}, refill_slot=refill_slot)
    assert [sub_types for _, sub_types in visits if sub_types] == [{"Gnome"}]
    refs = {move["asset_ref"] for move in proposal["moves"]}
    if refill_slot is not None:
        assert visits == [(refill_slot, {"Gnome"})]
        assert [(move["slot_index"], move["asset_ref"]) for move in proposal["moves"]] == [(refill_slot, "best-match")]
    else:
        assert refs == {"best-match", "ordinary-a", "ordinary-b", "ordinary-c"}
        assert all(move["evict_asset_ref"] != "holder" for move in proposal["moves"])


@pytest.mark.parametrize("bounds", [
    {"min_pp": 101, "max_pp": 100}, {"max_pp": -1},
    {"min_pp": "NaN"}, {"max_pp": "Infinity"}, {"min_pp": False},
])
def test_fill_plot_rejects_invalid_worker_pp_bounds(bounds):
    with pytest.raises(ValueError):
        fill_plot.clean_settings(bounds)


def test_fill_plot_finds_50_workers_in_range_before_shortlisting(monkeypatch):
    monkeypatch.setenv("CERES_LAND199", "1")
    report = _first_clear_report()
    row = report["plots"][0]
    row["facts"].update(terrain="plains", building_type="Mill", building_level=5)
    row["worksite_facts"] = {"project_type": "building_mill"}
    row["staking_facts"].update(max_workers_allowed=50, is_power_core_staked=True, is_energized=True)
    plot = SimpleNamespace(cards=[], base_cap=5001, terrain=lambda *_args: 0.0)
    cards = {
        **{f"strong-{i}": 300 for i in range(50)},
        "upper": 101,
        **{f"lower-{i}": 100 for i in range(49)},
        "too-low": 99,
    }

    def ranked(_report, _deed_uid, group_id, *, min_pp=None, max_pp=None, limit, reserved_asset_refs=(), **_kwargs):
        if group_id != "worker":
            return {"total": 0, "candidates": []}
        matches = [
            {"asset_ref": ref, "name": ref, "base_pp": pp, "splinter": "fire", "cooldown": {"ready": True}}
            for ref, pp in cards.items()
            if ref not in reserved_asset_refs and (min_pp is None or min_pp <= pp) and (max_pp is None or pp <= max_pp)
        ]
        return {"total": len(matches), "candidates": matches[:limit]}

    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_args, **_kwargs: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, *_args: sum(cards[move["asset_ref"]] for move in moves))
    result = fill_plot.propose_fill(
        report, "plot-1", player="owner",
        settings=fill_plot.clean_settings({
            "min_pp": 100, "max_pp": 101, "keep_current": True,
            "runis": False, "totems": False, "titles": False, "power_cores": False,
        }),
        planned_moves=[], details_by_id={},
    )

    assert result["worker_capacity"] == len(result["moves"]) == 50
    assert result["worksite_prompt"] is None
    assert [move["candidate"]["base_pp"] for move in result["moves"]] == [101] + [100] * 49
    assert len({move["asset_ref"] for move in result["moves"]}) == 50


def _first_clear_proposal(monkeypatch, *, planned_moves=None, free_runi=True):
    plot = SimpleNamespace(cards=[], base_cap=100000, terrain=lambda _color, _secondary=None: 0.0)
    report = _first_clear_report()

    def ranked(projected, _deed_uid, group_id, **kwargs):
        row = projected["plots"][0]
        if group_id == "runi" and not free_runi:
            return {"total": 0, "candidates": []}
        if group_id == "worker":
            assert row["worksite_facts"]["project_type"].startswith("worksite_")
            assert any(move.get("group_id") == "power_core" for move in kwargs["staged_moves"])
            slot = kwargs["slot"]
            candidate = {"asset_ref": f"worker-{slot}", "name": f"Worker {slot}", "base_pp": 1000,
                         "terrain_boost": 0, "splinter": "fire", "cooldown": {"ready": True}}
        else:
            candidate = {"asset_ref": f"item-{group_id}", "name": group_id, "boost": 0.1,
                         "cooldown": {"ready": True}}
        return {"total": 1, "candidates": [candidate]}

    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_args, **_kwargs: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, _details, _plots: float(len(moves)))
    return fill_plot.propose_fill(
        report, "plot-1", player="player0006", settings=fill_plot.clean_settings({}),
        planned_moves=planned_moves or [], details_by_id={},
    )


def test_first_clear_fill_proposes_power_five_workers_runi_totem_and_title(monkeypatch):
    result = _first_clear_proposal(monkeypatch)

    assert [move["group_id"] for move in result["moves"]] == [
        "power_core", "worker", "worker", "worker", "worker", "worker", "runi", "totem", "title",
    ]
    assert result["worker_capacity"] == 5
    assert result["worksite_prompt"] == "Choose a worksite to start the build"


def test_first_clear_fill_without_free_runi_omits_it_without_error(monkeypatch):
    result = _first_clear_proposal(monkeypatch, free_runi=False)

    assert [move["group_id"] for move in result["moves"]] == [
        "power_core", "worker", "worker", "worker", "worker", "worker", "totem", "title",
    ]
    assert result["item_available"]["runi"] == 0


def test_first_clear_fill_does_not_duplicate_a_staged_power_core(monkeypatch):
    result = _first_clear_proposal(monkeypatch, planned_moves=[{
        "deed_uid": "plot-1", "group_id": "power_core", "slot_index": 0,
        "action": "stake", "asset_ref": "staged-core", "evict_asset_ref": None,
    }])

    assert all(move["group_id"] != "power_core" for move in result["moves"])
    assert sum(move["group_id"] == "worker" for move in result["moves"]) == 5


def test_cleared_full_plot_keeps_existing_nothing_to_change_result(monkeypatch):
    cards = [{"asset_ref": f"resident-{slot}", "base": 1000, "slot": slot + 1} for slot in range(5)]
    plot = SimpleNamespace(cards=cards, base_cap=100000, terrain=lambda _color, _secondary=None: 0.0)
    report = _first_clear_report()
    report["plots"][0].update({"facts": {**report["plots"][0]["facts"], "worksite_type": "Grain Farm"},
                               "worksite_facts": {"project_type": "worksite_grain"}, "diagnostics": []})
    report["plots"][0]["staking_facts"].update({"max_workers_allowed": 5, "worker_count": 5, "is_power_core_staked": True})
    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_args, **_kwargs: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "rank_candidates", lambda *_args, **_kwargs: {"total": 0, "candidates": []})
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, _details, _plots: float(len(moves)))

    result = fill_plot.propose_fill(
        report, "plot-1", player="player0006",
        settings=fill_plot.clean_settings({"keep_current": True, "runis": False, "totems": False, "titles": False, "power_cores": False}),
        planned_moves=[], details_by_id={},
    )

    assert result["moves"] == []
    assert result["empty_slots_left"] == 0
    assert result["worksite_prompt"] is None


@pytest.mark.parametrize(("both", "selected", "expected"), [
    (False, None, ["neutral"]),
    (True, None, ["boost", "neutral", "zero-bonus"]),
    (False, "water,earth", ["boost", "zero-bonus"]),
    (False, "water", ["boost"]),
    (False, "", []),
])
def test_fill_filters_splinters_and_editions_before_shortlisting(monkeypatch, both, selected, expected):
    report = _first_clear_report()
    row = report["plots"][0]
    row["diagnostics"].clear()
    row["facts"]["worksite_type"] = "Grain Farm"
    row["worksite_facts"] = {"project_type": "worksite_grain"}
    row["staking_facts"].update(max_workers_allowed=5, is_power_core_staked=True)
    plot = SimpleNamespace(cards=[], base_cap=100000,
                           terrain=lambda color, *_: {"Blue": .1, "Red": -.5}.get(color, 0.0))
    cards = [("boost", "water", 7), ("zero-bonus", "earth", 12), ("neutral", "neutral", 12),
             ("other-edition", "neutral", 10), ("penalty", "fire", 12)]

    def ranked(_report, _deed_uid, group_id, *, edition=None, reserved_asset_refs=(), splinter=None,
               terrain_mode=None, **_kwargs):
        if group_id != "worker":
            return {"total": 0, "candidates": []}
        assert edition == frozenset({7, 12})
        matches = [
            {"asset_ref": ref, "name": ref, "splinter": kind, "base_pp": 100,
             "cooldown": {"ready": True}}
            for ref, kind, print_id in cards
            if ref not in reserved_asset_refs and print_id in edition
            and (not splinter or kind in splinter.split(",")) and (not terrain_mode or kind == "water")
        ]
        return {"total": len(matches), "candidates": matches}

    monkeypatch.setattr(fill_plot, "_plots_cached", lambda *_: {"plot-1": plot})
    monkeypatch.setattr(fill_plot, "rank_candidates", ranked)
    monkeypatch.setattr(fill_plot, "_priced", lambda _report, _deed, moves, *_: float(len(moves)))
    settings = fill_plot.clean_settings({"terrain_bonus_only": both, "terrain_neutral": True,
                                         "splinter": selected,
                                         "editions": [12, 7, 12], "keep_current": True,
                                         "land_cards": False, "runis": False, "totems": False,
                                         "titles": False, "power_cores": False})
    plan = fill_plot.propose_fill(report, "plot-1", player="owner", settings=settings,
                                 planned_moves=[], details_by_id={})
    assert [move["asset_ref"] for move in plan["moves"]] == expected
