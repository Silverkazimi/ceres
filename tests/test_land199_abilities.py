"""Synthetic Land 1.99 ability rules and compatibility cases."""

import os
import unittest
from unittest.mock import patch

from ceres.board import _resource_ability_rates
from ceres.land199 import active
from praetoria.land_reallocate import (
    MovableCard,
    Plot,
    _candidate_bloodline_total,
    _score_candidate_points_for_plot,
    card_abilities_boost,
    plot_abilities_boost,
    plot_bloodline_boost,
)


DETAILS = {
    1: {"sub_type": "Beast", "stats": {"land_abilities": [[["IRON", .2], ["AURA", .3], ["BLOODLINE", .1, "Beast"]]]}},
    2: {"sub_type": "Fae", "stats": {"land_abilities": [[["ORE", .4], ["ESSENCE", .5], ["BLOODLINE", .25, "Fae"]]]}},
    3: {"sub_type": "Beast"},
    4: {"sub_type": "Fae"},
}
ROSTER = [{"card_detail_id": n, "level": 1} for n in (1, 2, 3, 4)]


class Land199AbilityTests(unittest.TestCase):
    def test_switch_values(self):
        for value, expected in ((None, False), ("0", False), ("1", True), ("true", True), ("TRUE", True)):
            with self.subTest(value=value), patch.dict(os.environ, {"CERES_LAND199": value} if value is not None else {}, clear=True):
                self.assertEqual(active(), expected)

    def test_old_and_new_codes_boost_each_ore_and_essence_in_both_states(self):
        for switch in ("0", "1"):
            with self.subTest(switch=switch), patch.dict(os.environ, CERES_LAND199=switch):
                for ore in ("IRON", "TIN", "COPPER", "RHODIUM", "VANADIUM"):
                    self.assertEqual(card_abilities_boost(1, 1, ore, DETAILS), .2)
                    self.assertEqual(card_abilities_boost(2, 1, ore, DETAILS), .4)
                    self.assertEqual(plot_abilities_boost(ROSTER, ore, DETAILS), .4)
                for resource in ("AURA", "ESSENCE"):
                    self.assertEqual(card_abilities_boost(1, 1, resource, DETAILS), .3)
                    self.assertEqual(card_abilities_boost(2, 1, resource, DETAILS), .5)
                    self.assertEqual(plot_abilities_boost(ROSTER, resource, DETAILS), .5)
                self.assertEqual(card_abilities_boost(1, 1, "STONE", DETAILS), 0)

    def test_board_projection_maps_aliases_to_each_ore_and_essence(self):
        holders = [{"name": "Legacy", "land_abilities": [["IRON", .2], ["AURA", .3]]},
                   {"name": "New", "land_abilities": [["ORE", .4], ["ESSENCE", .5]]}]
        for switch in ("0", "1"):
            with self.subTest(switch=switch), patch.dict(os.environ, CERES_LAND199=switch):
                rates = _resource_ability_rates(holders, "IRON", .4)
                self.assertIsNotNone(rates)
                for ore in ("IRON", "TIN", "COPPER", "RHODIUM", "VANADIUM"):
                    self.assertEqual(rates[ore], (.4, "New"))
                self.assertEqual(rates["ESSENCE"], (.5, "New"))
                self.assertIsNone(_resource_ability_rates(holders, "IRON", .1))

    def test_cross_bloodline_total_uses_highest_when_on(self):
        with patch.dict(os.environ, CERES_LAND199="0"):
            self.assertAlmostEqual(_candidate_bloodline_total({"Beast": .1, "Fae": .25}), .35)
            self.assertAlmostEqual(plot_bloodline_boost(ROSTER, DETAILS), .25)  # existing plot calculation
        with patch.dict(os.environ, CERES_LAND199="1"):
            self.assertAlmostEqual(_candidate_bloodline_total({"Beast": .1, "Fae": .25}), .25)
            self.assertAlmostEqual(plot_bloodline_boost(ROSTER, DETAILS), .25)
            self.assertAlmostEqual(plot_bloodline_boost(ROSTER[:2], DETAILS), 0)

    def test_candidate_scorer_combines_two_triggered_bloodlines_by_switch(self):
        # The incoming Fae companion activates the Fae holder alongside the Beast pair.
        cards = [
            {"asset_ref": f"resident-{detail_id}", "slot": slot, "base": 100,
             "color": "Red", "card_detail_id": detail_id, "level": 1}
            for slot, detail_id in enumerate((1, 3, 2), start=1)
        ]
        plot = Plot("synthetic-deed", "1-1-1", "common", "occupied", "GRAIN",
                    "T", 5, 1.0, 100_000, {"Red": 0.0}, cards)
        candidate = MovableCard("Fae companion", "Red", 100, 0.0, "idle", None,
                                card_detail_id=4, level=1, asset_ref="incoming-fae")

        with patch.dict(os.environ, {}, clear=True):
            scored = _score_candidate_points_for_plot(
                plot, [candidate], target_slot_occupant=None, details_by_id=DETAILS)
            self.assertEqual(len(scored), 1)
            self.assertAlmostEqual(scored[0][2]["own_harvest_delta"], 135.0)

        with patch.dict(os.environ, CERES_LAND199="1"):
            scored = _score_candidate_points_for_plot(
                plot, [candidate], target_slot_occupant=None, details_by_id=DETAILS)
            self.assertEqual(len(scored), 1)
            self.assertAlmostEqual(scored[0][2]["own_harvest_delta"], 125.0)


if __name__ == "__main__":
    unittest.main()
