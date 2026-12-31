"""IN-1264: the real routing v2 claim() operations are accepted by the real /api/confirm/intent router.

Only the outside world is absent (no Hive, no Splinterlands); the run service, the claim and the confirm router are real."""
import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import routes_confirm, routing_runs_v2 as runs
from tests.ceres.test_routing_v2_service import _preview

PLAYER = "fixtureowner"


def _client(tmp_path):
    app = FastAPI()
    app.include_router(routes_confirm.router)
    (tmp_path / "data").mkdir(exist_ok=True)
    app.state.ceres_config = types.SimpleNamespace(player=None, root=str(tmp_path / "data"))
    return TestClient(app)


def _claimed_operations(tmp_path):
    with runs.locked(tmp_path / "runs", PLAYER) as folder:
        record = runs.create(folder, PLAYER, _preview(PLAYER), {"sale_dec"})
        bundle_id = record["manifest"]["bundles"][0]["id"]
        return runs.claim(folder, record, bundle_id, {"sale_dec"}, True)["operations"]


def _with_nonce(operations, nonce):
    copy = json.loads(json.dumps(operations))
    for operation in copy:
        payload = json.loads(operation[1]["json"])
        payload["n"] = nonce
        operation[1]["json"] = json.dumps(payload, separators=(",", ":"))
    return copy


def test_real_v2_claim_operations_are_accepted_by_confirm_intent(tmp_path):
    operations = _claimed_operations(tmp_path)
    nonces = [json.loads(op[1]["json"])["n"] for op in operations]
    assert nonces and all(len(n) == 24 for n in nonces)   # the real shape, not a fixture shape
    with _client(tmp_path) as client:
        response = client.post(f"/api/confirm/intent?player={PLAYER}",
                               json={"operations": operations, "attempt": "0123456789abcdef", "event": "begin", "staged": "none"})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("nonce", ["a" * 23, "a" * 25, "g" * 24, "a" * 24 + "-", "a" * 12 + " " + "a" * 11, "", "0123456789abcdef0123456\n"])
def test_malformed_nonces_still_get_422(tmp_path, nonce):
    operations = _with_nonce(_claimed_operations(tmp_path), nonce)
    with _client(tmp_path) as client:
        response = client.post(f"/api/confirm/intent?player={PLAYER}",
                               json={"operations": operations, "attempt": "0123456789abcdef", "event": "begin", "staged": "none"})
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid confirmation intent"}


def test_the_other_accepted_nonce_shapes_are_unchanged():
    for ok in ("abcdefghij", "0123456789abcdef", "123e4567-e89b-12d3-a456-426614174000", "0123456789abcdef01234567"):
        assert routes_confirm.NONCE.match(ok), ok
    for bad in ("abcdefghijk", "0123456789abcdef0", "0123456789abcdef0123456789"):
        assert not routes_confirm.NONCE.match(bad), bad
