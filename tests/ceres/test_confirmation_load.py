"""A blocked ledger must leave the ASGI loop responsive; diagnostics are optional."""
import asyncio
import threading
import time
from types import SimpleNamespace

from ceres import routes_confirm as confirm


def _ops():
    return [["custom_json", {"id": "sm_land_operation", "json": {"n": "abcdefghij"},
                             "required_posting_auths": ["alice"], "required_auths": []}]]


def test_slow_intent_ledger_does_not_block_loop(monkeypatch):
    monkeypatch.setattr(confirm, "_require_same_origin", lambda request: None)
    monkeypatch.setattr(confirm, "player_for_request", lambda request, player: "alice")
    monkeypatch.setattr(confirm.client_limits, "limit", lambda *args: None)
    entered = threading.Event()
    original = confirm._load

    def slow_load(path):
        entered.set()
        time.sleep(0.25)
        return original(path)

    monkeypatch.setattr(confirm, "_load", slow_load)

    class Request:
        app = SimpleNamespace(state=SimpleNamespace(ceres_config=SimpleNamespace(root=None)))

        async def json(self):
            return {"operations": _ops(), "event": "begin", "attempt": "a" * 16}

    async def run():
        began = time.monotonic()
        beat = []
        asyncio.get_running_loop().call_later(0.03, lambda: beat.append(time.monotonic() - began))
        task = asyncio.create_task(confirm.intent(Request(), "alice"))
        result = await asyncio.wait_for(task, timeout=2)
        assert result["ok"] is True
        assert entered.is_set()
        assert beat and beat[0] < 0.12

    asyncio.run(run())


def test_instrumentation_failure_does_not_fail_durable_update(monkeypatch):
    class BrokenLog:
        def info(self, *args, **kwargs):
            raise RuntimeError("logger unavailable")

    monkeypatch.setattr(confirm, "_LOG", BrokenLog())
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ceres_config=SimpleNamespace(root=None))))

    async def run():
        result = await asyncio.wait_for(confirm._ledger_off_loop("intent", confirm.ledger_update, request, "alice", _ops(),
                                                lambda row: {"recorded": True}), timeout=2)
        assert result == {"recorded": True}

    asyncio.run(run())
