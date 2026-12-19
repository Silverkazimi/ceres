"""L20-1-6 (Land 2.0 readiness): `ore_split_expectation` without thresholds.

Pinned on the whitepaper page's table (0 and 100k columns, now live) and on the ranges of
`library/plans/land20-vs-ceres-2026-11-25.md` section 6 (one straight line from 0 to 100,000 base PP).
The withdrawn 25k/50k mode "official" is kept only as an explicit alternative.
"""
from __future__ import annotations

import pytest

from praetoria.ore_split import ORES, ore_split_expectation

# base PP -> (Rhodium min, max, Vanadium min, max) percent, the comparison's own figures (two decimals)
RANGES = {
    35_625: (1.07, 3.56, 0.36, 1.07),
    45_100: (1.35, 4.51, 0.45, 1.35),
    50_000: (1.50, 5.00, 0.50, 1.50),
    57_500: (1.73, 5.75, 0.58, 1.73),
    100_000: (3.00, 10.00, 1.00, 3.00),
}


@pytest.mark.parametrize("base_pp", sorted(RANGES))
def test_rare_ore_ranges_of_the_comparison(base_pp):
    r = ore_split_expectation(base_pp)
    got = (r["RHODIUM"]["min"], r["RHODIUM"]["max"], r["VANADIUM"]["min"], r["VANADIUM"]["max"])
    assert got == pytest.approx(RANGES[base_pp], abs=0.011)


def test_default_is_none_and_the_line_is_straight():
    assert ore_split_expectation(10_000) == ore_split_expectation(10_000, "none")
    r = ore_split_expectation(10_000)
    assert r["RHODIUM"]["max"] == pytest.approx(1.0) and r["VANADIUM"]["max"] == pytest.approx(0.3)
    half = ore_split_expectation(50_000)
    assert (half["IRON"]["min"], half["IRON"]["max"], half["IRON"]["mid"]) == (60.0, 80.0, 70.0)
    assert half["TIN"]["min"] == pytest.approx(15.0) and half["COPPER"]["max"] == pytest.approx(12.5)


def test_the_baseline_and_the_100k_column_equal_the_published_table():
    low = ore_split_expectation(0)
    top = ore_split_expectation(100_000)
    assert {o: (low[o]["min"], low[o]["max"]) for o in ORES} == {
        "IRON": (70, 90), "TIN": (10, 25), "COPPER": (0, 10), "RHODIUM": (0, 0), "VANADIUM": (0, 0)}
    assert {o: (top[o]["min"], top[o]["max"]) for o in ORES} == {
        "IRON": (50, 70), "TIN": (20, 35), "COPPER": (5, 15), "RHODIUM": (3, 10), "VANADIUM": (1, 3)}


def test_every_ore_can_appear_on_a_small_mine():
    r = ore_split_expectation(1_000)
    assert r["RHODIUM"]["max"] > 0 and r["VANADIUM"]["max"] > 0


def test_withdrawn_threshold_mode_is_only_explicit():
    assert ore_split_expectation(10_000, "official")["RHODIUM"]["max"] == 0
    assert ore_split_expectation(50_000, "official")["VANADIUM"]["max"] == 0
    assert ore_split_expectation(57_500, "official")["VANADIUM"]["max"] == pytest.approx(0.45, abs=0.011)
    assert ore_split_expectation(100_000, "official") == ore_split_expectation(100_000)
    for ore in ("IRON", "TIN", "COPPER"):
        assert ore_split_expectation(40_000, "official")[ore] == ore_split_expectation(40_000)[ore]


def test_shares_are_monotone_in_base_pp():
    for mode in ("none", "official"):
        prev = None
        for pp in range(0, 100_001, 2_500):
            cur = ore_split_expectation(pp, mode)
            if prev:
                for ore in ("TIN", "COPPER", "RHODIUM", "VANADIUM"):
                    assert cur[ore]["mid"] >= prev[ore]["mid"] - 1e-12, (mode, pp, ore)
                assert cur["IRON"]["mid"] <= prev["IRON"]["mid"] + 1e-12
            prev = cur


def test_input_is_clamped_to_the_100k_cap_and_validated():
    assert ore_split_expectation(250_000) == ore_split_expectation(100_000)
    assert ore_split_expectation(-5) == ore_split_expectation(0)
    assert ore_split_expectation("57500") == ore_split_expectation(57_500)
    for bad in (None, "x", float("nan"), True):
        with pytest.raises(ValueError):
            ore_split_expectation(bad)
    with pytest.raises(ValueError):
        ore_split_expectation(1, "removed")
    with pytest.raises(TypeError):
        ore_split_expectation(1, "none", "R1")
