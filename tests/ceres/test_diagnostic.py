"""Offline checks for the quick-capture timing event and status storage."""

from types import SimpleNamespace

from ceres import capture
from ceres.config import CeresConfig
from praetoria.land_analysis import LandClient


def test_quick_capture_emits_phase_times_without_changing_report(tmp_path, monkeypatch):
    report = {"plots": [], "capture": {"requests": 1, "cache_hits": 0}}
    land_client = SimpleNamespace(bundle_diagnostics=[{"page_count": 999}])

    class FakeCapture:
        def __init__(self):
            self.land_client = land_client

        def capture_quick(self, player, include_asset_ids=False):
            assert player == "sample01"
            assert include_asset_ids is True
            self.land_client.bundle_diagnostics.append({"page_count": 2, "pages": [{"bytes": 10}, {"bytes": 20}]})
            return report

    monkeypatch.setattr(capture, "_shared_capture", FakeCapture)
    monkeypatch.setattr(capture, "_start_optional_balances", lambda player: (None, None))
    monkeypatch.setattr(capture, "_finish_optional_balances", lambda *args: {})
    monkeypatch.setattr(capture, "_tc_balance", lambda value: None)
    monkeypatch.setattr(capture, "_permit_balance", lambda value: None)
    monkeypatch.setattr(capture.aura_lab_state, "observe_capture", lambda *args: None)
    monkeypatch.setattr(capture.aura_lab_state, "permit_balance_view", lambda value: value)

    def save(config, player, value, timing):
        assert value is report
        timing.update(projection_seconds=0.125, board_bytes=42)
        return value

    monkeypatch.setattr(capture, "_save_merged", save)
    monkeypatch.setattr(capture, "_self_heal_refetches", lambda config, player, value, **kw: value)
    events = []
    config = CeresConfig(root=tmp_path)
    capture._capture_quick_body(config, "sample01", lambda name, **fields: events.append((name, fields)), known_plots=0)
    diagnostic = next(fields["diagnostic"] for name, fields in events if name == "board_load_diagnostic")
    assert diagnostic["capture_seconds"] >= 0
    assert diagnostic["deed_bundles"] == [{"page_count": 2, "pages": [{"bytes": 10}, {"bytes": 20}]}]
    assert diagnostic["final"] == {"projection_seconds": 0.125, "board_bytes": 42}
    assert report["plots"] == []
    assert "board_load_diagnostic" not in report


def test_delivery_record_is_visible_in_capture_status():
    player = "sample01"
    capture._run_state[player] = capture._RunState(board_load_diagnostic={"capture_seconds": 2.0})
    try:
        capture.record_board_delivery(player, 0.1234, 321)
        status = capture.CaptureStatus(board_load_diagnostic=capture._run_state[player].board_load_diagnostic)
        assert status.as_dict()["board_load_diagnostic"] == {
            "capture_seconds": 2.0, "delivery_seconds": 0.123, "delivery_bytes": 321,
        }
    finally:
        capture._run_state.pop(player, None)


def test_bundle_returns_with_old_response_metadata_and_raising_diagnostic_sink():
    payload = {"status": "success", "data": {"deeds": [], "worksite_details": [], "staking_details": []}}

    class OldTransport:
        def get_json(self, _url):
            return SimpleNamespace(data=payload, retrieved_at="now", attempts=1, etag=None, reused=False)

    class RaisingSink:
        def append(self, _value):
            raise RuntimeError("diagnostic sink failed")

    client = LandClient()
    client.transport = OldTransport()
    client.bundle_diagnostics = RaisingSink()
    result = client.bundle("sample01")
    assert result.data["data"] == {**payload["data"], "building_details": [], "has_more": False}


def test_diagnostic_failures_keep_capture_result_and_functional_event_order(tmp_path, monkeypatch):
    report = {"plots": [], "capture": {"requests": 1, "cache_hits": 0}}

    class RaisingMetadata:
        @property
        def bundle_diagnostics(self):
            raise RuntimeError("optional metadata failed")

    class FakeCapture:
        land_client = RaisingMetadata()

        def capture_quick(self, player, include_asset_ids=False):
            return report

    monkeypatch.setattr(capture, "_shared_capture", FakeCapture)
    monkeypatch.setattr(capture, "_start_optional_balances", lambda player: (None, None))
    monkeypatch.setattr(capture, "_finish_optional_balances", lambda *args: {})
    monkeypatch.setattr(capture, "_tc_balance", lambda value: None)
    monkeypatch.setattr(capture, "_permit_balance", lambda value: None)
    monkeypatch.setattr(capture.aura_lab_state, "observe_capture", lambda *args: None)
    monkeypatch.setattr(capture.aura_lab_state, "permit_balance_view", lambda value: value)
    monkeypatch.setattr(capture, "_save_merged", lambda config, player, value, timing: value)
    monkeypatch.setattr(capture, "_self_heal_refetches", lambda config, player, value, **kw: value)

    events = []

    def raising_serializer(name, **fields):
        if name == "board_load_diagnostic":
            raise ValueError("diagnostic serialization failed")
        events.append(name)

    capture._capture_quick_body(CeresConfig(root=tmp_path), "sample01", raising_serializer, known_plots=0)
    assert events == ["phase", "phase", "phase", "phase", "done"]
    assert report["plots"] == []
    assert "board_load_diagnostic" not in report
