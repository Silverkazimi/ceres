""": live Title catalogue entries omit boost while item IDs remain available."""

from datetime import datetime, timezone

import pytest

from ceres.board import _bonus_for_plot, _unassigned_item_family
from ceres.candidates import _item_rows, _picker_item_rarity
from praetoria.land_analysis import available_item_ids, item_catalogue_lookup, item_detail_id_from_uid, normalize_item


# Trimmed from public /players/item_details and /land/stake/items/*/available.
@pytest.mark.parametrize("catalogue_title", [
    {"id": 332, "name": "The Proven", "type": "Title", "data": None},
    {"id": 332, "name": "The Proven", "type": "Title", "boost": 0.1},
])
def test_title_available_and_picker_in_new_and_old_catalogue_shapes(catalogue_title):
    response = {"status": "success", "data": {"ids": [{"uid": "I-332-VL54ALDTCW"}]}}
    ids = available_item_ids(response)
    detail_id = item_detail_id_from_uid(ids[0]["uid"])
    catalogue = item_catalogue_lookup({"item_catalogue": [catalogue_title]})
    assert catalogue[detail_id]["boost"] == 0.1

    report = {
        "item_catalogue": [catalogue_title],
        "unassigned_items": {"title": {
            "capturable": True, "count": 1,
            "items": [{"item_detail_id": detail_id, "name": "The Proven", "count": 1}],
            "uids": ids,
        }},
    }
    assert _unassigned_item_family(report, "title", [])["count"] == 1
    rows, _ = _item_rows(report, "title", datetime(2026, 12, 16, tzinfo=timezone.utc))
    assert len(rows) == 1
    assert rows[0].facts["boost"] == 0.1
    assert _picker_item_rarity(rows[0]) == "rare"


def test_live_staked_title_and_unchanged_totem_core_shapes():
    deed_uid = "I-295-116f9bb372e311"
    items = [normalize_item(raw).facts for raw in [
        {"uid": "I-320-E89EPS9S8W", "item_detail_id": 320, "stake_type_uid": "STK-LND-TOT", "name": "Epic Totem", "boost": "0.500"},
        {"uid": "I-347-C5LG53J600", "item_detail_id": 347, "stake_type_uid": "STK-LND-TTL", "name": "The Mystic", "boost": "0.100"},
        {"uid": "I-322-64211801b0d120", "item_detail_id": 322, "stake_type_uid": "STK-LND-PCR", "name": "Power Core", "boost": "0.000"},
    ]]
    bonus = _bonus_for_plot({deed_uid: items}, deed_uid, {"title_boost": 0.1, "totem_boost": 0.5})
    assert (bonus["title"]["name"], bonus["title"]["rarity"], bonus["title"]["boost"]) == ("The Mystic", "rare", 0.1)
    assert bonus["totem"]["name"] == "Epic Totem"
    assert bonus["power_core"]["name"] == "Power Core"
    assert item_catalogue_lookup({"item_catalogue": [
        {"id": 318, "name": "Common Totem", "boost": 0.1},
        {"id": 322, "name": "Power Core", "boost": 0},
    ]})[318]["boost"] == 0.1
