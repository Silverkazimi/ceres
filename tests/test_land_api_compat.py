import json
from pathlib import Path

import pytest

from ceres.harvest import parse_region_balances
from ceres.routes_wallet import regions_section
from praetoria.land_analysis import LandClient
from praetoria.errors import SchemaError
from praetoria import land_analysis
from praetoria.transport import ResponseData


class Pages:
    def __init__(self):
        self.urls = []

    def get_json(self, url):
        self.urls.append(url)
        page = len(self.urls)
        data = {
            "deeds": [{"plot_id": page}],
            "worksite_details": [{"deed_uid": f"w{page}"}],
            "staking_details": [{"deed_uid": f"s{page}"}],
            "building_details": [{"deed_uid": f"b{page}"}],
            "has_more": page == 1,
        }
        if page == 1:
            data["next_cursor"] = 101
        return ResponseData({"status": "success", "data": data}, "now", 1)


class OnePayload:
    def __init__(self, payload):
        self.payload = payload

    def get_json(self, _url):
        return ResponseData(self.payload, "now", 1)


class RepeatingCursor:
    def __init__(self, cursor):
        self.cursor = cursor
        self.calls = 0

    def get_json(self, _url):
        self.calls += 1
        data = {"deeds": [], "worksite_details": [], "staking_details": [], "has_more": True, "next_cursor": self.cursor}
        return ResponseData({"status": "success", "data": data}, "now", 1)


def test_bundle_follows_cursor_and_concatenates_every_join_array():
    transport = Pages()
    result = LandClient(transport=transport).bundle("sample01")
    data = result.data["data"]
    assert transport.urls == [
        "https://vapi.splinterlands.com/land/deeds?status=collection&player=sample01",
        "https://vapi.splinterlands.com/land/deeds?status=collection&player=sample01&offset=101",
    ]
    assert [row["plot_id"] for row in data["deeds"]] == [1, 2]
    for key, prefix in (("worksite_details", "w"), ("staking_details", "s"), ("building_details", "b")):
        assert [row["deed_uid"] for row in data[key]] == [prefix + "1", prefix + "2"]
    assert data["has_more"] is False
    assert "next_cursor" not in data


def test_bundle_diagnostic_counts_physical_pages_without_changing_payload():
    class TimedPages(Pages):
        def get_json(self, url):
            result = super().get_json(url)
            return ResponseData(result.data, result.retrieved_at, 2, decoded_bytes=100 + len(self.urls),
                                retry_wait_seconds=0.25)

    client = LandClient(transport=TimedPages())
    result = client.bundle("sample01")
    diagnostic = client.bundle_diagnostics[0]
    assert diagnostic["page_count"] == 2
    assert [page["bytes"] for page in diagnostic["pages"]] == [101, 102]
    assert [page["retries"] for page in diagnostic["pages"]] == [1, 1]
    assert [page["retry_wait_seconds"] for page in diagnostic["pages"]] == [0.25, 0.25]
    assert all(page["wall_seconds"] >= 0 for page in diagnostic["pages"])
    assert [row["plot_id"] for row in result.data["data"]["deeds"]] == [1, 2]


def test_nested_region_balances_reach_wallet_and_harvest_parsers():
    fixture = Path(__file__).parent / "fixtures" / "land" / "regional-balances-live-shape.json"
    payload = json.loads(fixture.read_text())
    result = LandClient(transport=OnePayload(payload)).regional_balances("sample01").data
    wallet = regions_section(result)[0]["balances"]
    harvest = parse_region_balances(result)["PR-TEST-1"]["balances"]
    assert wallet == harvest
    assert wallet["RESEARCH"] == 2.623
    assert wallet["GRAIN"] == wallet["WOOD"] == wallet["STONE"] == wallet["IRON"] == wallet["AURA"] == 0


def test_bundle_rejects_non_advancing_cursor():
    transport = RepeatingCursor(1)
    client = LandClient(transport=transport)
    # First page cursor 1 is valid; second page repeating cursor 1 is not.
    with pytest.raises(SchemaError, match="advancing next_cursor"):
        client.bundle("sample01")
    assert transport.calls == 2


def test_bundle_rejects_invalid_cursor():
    with pytest.raises(SchemaError, match="valid advancing next_cursor"):
        LandClient(transport=RepeatingCursor("bad")).bundle("sample01")


def test_bundle_enforces_page_cap():
    class Endless:
        def __init__(self):
            self.calls = 0

        def get_json(self, _url):
            self.calls += 1
            data = {"deeds": [], "worksite_details": [], "staking_details": [], "has_more": True,
                    "next_cursor": self.calls}
            return ResponseData({"status": "success", "data": data}, "now", 1)

    transport = Endless()
    with pytest.raises(SchemaError, match="page limit"):
        LandClient(transport=transport).bundle("sample01")
    assert transport.calls == 50


def test_bundle_enforces_merged_size_cap(monkeypatch):
    monkeypatch.setattr(land_analysis, "MAX_LAND_DEEDS_MERGED_BYTES", 1)
    page = {"status": "success", "data": {"deeds": [], "worksite_details": [], "staking_details": []}}
    with pytest.raises(SchemaError, match="merged size limit"):
        LandClient(transport=OnePayload(page)).bundle("sample01")


def test_flat_regional_balance_rows_pass_through_unchanged():
    payload = {"status": "success", "data": [{"region_uid": "PR-TEST-1", "grain": 4, "wood": 2}]}
    result = LandClient(transport=OnePayload(payload)).regional_balances("sample01").data
    assert result == payload


def test_malformed_resource_balance_entry_raises():
    payload = {"status": "success", "data": [{"region_uid": "PR-TEST-1", "resource_balances": ["bad"]}]}
    with pytest.raises(SchemaError, match="entry is malformed"):
        LandClient(transport=OnePayload(payload)).regional_balances("sample01")
