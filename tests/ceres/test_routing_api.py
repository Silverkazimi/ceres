""" B1: the routing setup's server surface -- PATCH operations, 304 on an unchanged ETag, no access without a login, the run's own exclusions
and hand-off mark, and a preview that prices the STORED setup, never the list a page sends. Every account, region and id here is invented."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("ecdsa")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ceres import client_limits, routes_auth, routes_me, routing_store
from ceres import harvest_routing as routing
from ceres import routes_harvest_routing as harvest_routes
from ceres import routing_runs_v2 as runs
from ceres.app import create_app
from ceres.config import CeresConfig
from tests.ceres.test_auth_core import authority, make_key
from tests.ceres.test_auth_routes import login

ONE, TWO = "fixture-one", "fixture-two"
REGION = "ZZ-TEST-1"
COUNTER = iter(range(1, 10**6))


@pytest.fixture(autouse=True)
def _limits_off(monkeypatch):
    monkeypatch.setenv(client_limits.ENV_SWITCH, "off")


def build(tmp_path):
    one, one_pub = make_key(301)
    two, two_pub = make_key(302)
    app = FastAPI()
    app.state.ceres_config = SimpleNamespace(host="127.0.0.1", port=27390, player=None, root=tmp_path)
    app.state.authority_reader = lambda account: {ONE: {"posting": authority(1, [(one_pub, 1)]), "delegates": {}},
                                                  TWO: {"posting": authority(1, [(two_pub, 1)]), "delegates": {}}}[account]
    app.include_router(routes_auth.router)
    app.include_router(routes_me.router)
    client = TestClient(app, base_url="http://127.0.0.1:27390", raise_server_exceptions=False, headers={"Origin": "http://127.0.0.1:27390"})
    tokens = {name: login(client, name, signer)[0].json()["token"] for name, signer in ((ONE, one), (TWO, two))}
    return client, {name: {"Authorization": "Bearer " + token} for name, token in tokens.items()}


def sale(route_id, symbol="IRON", quantity="20"):
    return {"id": route_id, "kind": "sell", "source_region": REGION, "symbol": symbol, "destination_symbol": "DEC",
            "quantity_mode": "percent", "quantity": quantity, "slippage": "2.5"}


def op(**fields):
    return {"op_id": f"api-op-{next(COUNTER)}", **fields}


def test_routing_changes_only_by_patch_with_a_login_and_an_unchanged_etag_answers_304(tmp_path):
    client, h = build(tmp_path)
    assert client.get("/api/me/routing").status_code == 401
    assert client.patch("/api/me/routing", json={"ops": [op(type="add", rule=sale("r-1"))]}).status_code == 401
    added = client.patch("/api/me/routing", json={"ops": [op(type="add", rule=sale("r-1"))]}, headers=h[ONE])
    assert added.status_code == 200 and added.json()["revision"] == 1
    tag = added.headers["etag"]
    assert client.get("/api/me/routing", headers={**h[ONE], "If-None-Match": tag}).status_code == 304
    assert client.get("/api/me/routing", headers=h[TWO]).json() == {"exists": False}          # one account never sees another's
    # the same route again (another device, same region + resource + kind + target): refused with the stored copy and the route that exists
    twin = client.patch("/api/me/routing", json={"ops": [op(type="add", rule=sale("r-2"))]}, headers=h[ONE])
    assert twin.status_code == 409 and twin.json()["code"] == "duplicate" and twin.json()["existing_id"] == "r-1"
    assert [rule["id"] for rule in twin.json()["current"]["payload"]["rules"]] == ["r-1"]
    # a stale If-Match is refused, a fresh one applies
    edit = client.patch("/api/me/routing", json={"ops": [op(type="set", id="r-1", field="quantity", value="30")]}, headers={**h[ONE], "If-Match": tag})
    assert edit.status_code == 200 and edit.json()["revision"] == 2
    assert client.patch("/api/me/routing", json={"ops": [op(type="floor", value="5")]}, headers={**h[ONE], "If-Match": tag}).status_code == 412
    # a replayed op_id changes nothing; more than 50 changes in one request are refused whole
    replay = op(type="floor", value="7")
    first = client.patch("/api/me/routing", json={"ops": [replay]}, headers=h[ONE]).json()["revision"]
    assert client.patch("/api/me/routing", json={"ops": [replay]}, headers=h[ONE]).json()["revision"] == first
    many = [op(type="floor", value=str(n)) for n in range(routing_store.MAX_OPS + 1)]
    assert client.patch("/api/me/routing", json={"ops": many}, headers=h[ONE]).status_code == 422
    assert client.get("/api/me/routing", headers=h[ONE]).json()["payload"]["protected_wallet_dec"] == "7"


def _preview_client(tmp_path, monkeypatch, signed_in):
    root = tmp_path / ".ceres"
    pools = {symbol: routing.Pool(index, symbol, Decimal("100000000"), Decimal("100000000"), Decimal("1000000"), symbol == "SPS")
             for index, symbol in enumerate(("GRAIN", "WOOD", "STONE", "IRON", "SPS"), 1)}
    balances = {(REGION, "IRON"): Decimal("1000"), (routing.INVENTORY, "DEC"): Decimal("100000"), (routing.INVENTORY, "SPS"): Decimal("0")}
    monkeypatch.setattr(harvest_routes, "_context", lambda request, player: {
        "public": {"blocked": False, "observed_at": "offline-fixture", "signing_enabled": False, "regions": [{"region_uid": REGION}]},
        "pools": pools, "ledger": routing.Ledger(balances)})
    monkeypatch.setattr(harvest_routes, "_receipts", lambda request, player, ids: {(REGION, "IRON"): Decimal("1000")})
    monkeypatch.setattr(routes_auth, "session_account", lambda request: signed_in)
    config = CeresConfig(root=root, player=ONE)
    config.routing_kinds = {"sale_dec"}
    return root, TestClient(create_app(config))


def _bound(client, setup, rules=None):
    return client.post(f"/api/harvest/routing/preview?player={ONE}", json={
        "scope": {"kind": "regions", "region_uids": [REGION]}, "phase": "after", "manifest_version": 2, "setup": setup,
        **({"rules": rules} if rules is not None else {}), "slippage": "2.5", "reserves": [], "harvest_attempt_ids": ["offline-receipt"]})


def test_the_preview_prices_the_stored_setup_and_ignores_rules_the_page_sends(tmp_path, monkeypatch):
    root, client = _preview_client(tmp_path, monkeypatch, ONE)
    document, _ = routing_store.apply_ops(root, ONE, [op(type="add", rule=sale("r-1", quantity="40")), op(type="floor", value="3")])
    tag = routing_store.player_space.etag(document)
    tampered = [{**sale("r-1", quantity="100")}, sale("r-9", symbol="GRAIN")]
    reply = _bound(client, {"etag": tag, "rule_ids": ["r-1"]}, rules=tampered)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["setup_revision"] == document["revision"] and body["setup_etag"] == tag
    assert [rule["id"] for rule in body["rules"]] == ["r-1"] and str(body["rules"][0]["quantity"]) == "40"   # the stored 40%, not the page's 100%
    saved = harvest_routes.harvest_evidence.load_preview(ONE, body["preview_id"], body["preview_digest"])
    assert saved["protected_wallet_dec"] == "3" and saved["setup_revision"] == document["revision"]   # the stored floor, bound in the record Sign uses


def test_a_bound_preview_needs_this_players_login_and_the_current_stored_version(tmp_path, monkeypatch):
    root, client = _preview_client(tmp_path, monkeypatch, TWO)
    document, _ = routing_store.apply_ops(root, ONE, [op(type="add", rule=sale("r-1"))])
    tag = routing_store.player_space.etag(document)
    assert _bound(client, {"etag": tag, "rule_ids": ["r-1"]}).status_code == 403                     # signed in as another account
    monkeypatch.setattr(routes_auth, "session_account", lambda request: ONE)
    assert _bound(client, "not-a-reference").status_code == 422
    assert _bound(client, {"etag": '"0:0"', "rule_ids": ["r-1"]}).status_code == 412                 # the page shows an older version
    assert _bound(client, {"etag": tag, "rule_ids": ["r-404"]}).status_code == 409                   # a route the store does not have
    removed, _ = routing_store.apply_ops(root, ONE, [op(type="remove", id="r-1")])
    assert _bound(client, {"etag": routing_store.player_space.etag(removed), "rule_ids": ["r-1"]}).status_code == 409


def _run_record():
    members = [{"route_id": "r-1", "kind": "sale_dec"}, {"route_id": "r-2", "kind": "sale_dec"}, {"route_id": "r-3", "kind": "lp_wallet"}]
    return {"player": ONE, "state": "running", "manifest": {"bundles": [{"id": "b-1", "operations": [{"members": members}]}]},
            "bundles": {"b-1": {"state": "planned"}}}


def test_run_exclusions_live_in_the_run_and_only_a_planned_bundles_sale_shares_can_change(monkeypatch):
    writes = []
    monkeypatch.setattr(runs, "write", lambda folder, record: writes.append(list(record.get("excluded_route_ids", []))))
    record = _run_record()
    runs.set_excluded(None, record, "b-1", "r-2", True)
    runs.set_excluded(None, record, "b-1", "r-1", True)
    runs.set_excluded(None, record, "b-1", "r-2", False)
    assert record["excluded_route_ids"] == ["r-1"] and writes[-1] == ["r-1"]
    for route_id, excluded in (("r-3", True), ("r-404", True), ("r-1", "yes")):
        with pytest.raises(routing.RoutingError):
            runs.set_excluded(None, record, "b-1", route_id, excluded)
    record["bundles"]["b-1"]["state"] = "claimed"
    with pytest.raises(routing.RoutingError):
        runs.set_excluded(None, record, "b-1", "r-2", True)


def test_a_claimed_bundle_is_handed_to_the_wallet_once(monkeypatch):
    monkeypatch.setattr(runs, "write", lambda folder, record: None)
    record = _run_record()
    with pytest.raises(routing.RoutingError):
        runs.hand_off(None, record, "b-1")                                    # nothing claimed yet
    record["bundles"]["b-1"] = {"state": "claimed", "claim": {"member_nonces": ["n-1", "n-2"]}}
    assert runs.hand_off(None, record, "b-1") == {"bundle_id": "b-1", "member_nonces": ["n-1", "n-2"]}
    with pytest.raises(routing.RoutingError, match="No second signature"):
        runs.hand_off(None, record, "b-1")                                    # a second tab or a replayed click


def test_a_v2_preview_of_a_route_list_the_page_sends_is_refused(tmp_path, monkeypatch):
    """ review: without a stored-setup reference, routes sent by a page are never priced."""
    _root, client = _preview_client(tmp_path, monkeypatch, ONE)
    answer = client.post(f"/api/harvest/routing/preview?player={ONE}", json={
        "scope": {"kind": "regions", "region_uids": [REGION]}, "phase": "after", "manifest_version": 2,
        "rules": [sale("r-9", quantity="100")], "slippage": "2.5", "reserves": [], "harvest_attempt_ids": ["offline-receipt"]})
    assert answer.status_code == 422 and "stored routing setup" in answer.text


def test_a_v1_preview_of_a_route_list_the_page_sends_is_refused(tmp_path, monkeypatch):
    """ follow-up (maintainer, 21 Dec 2026): the old v1 preview prices only the stored setup too; routes sent by a page are refused."""
    _root, client = _preview_client(tmp_path, monkeypatch, ONE)
    answer = client.post(f"/api/harvest/routing/preview?player={ONE}", json={
        "scope": {"kind": "regions", "region_uids": [REGION]}, "phase": "after",
        "rules": [sale("r-9", quantity="100")], "slippage": "2.5", "reserves": [], "harvest_attempt_ids": ["offline-receipt"]})
    assert answer.status_code == 422 and "stored routing setup" in answer.text


@pytest.mark.parametrize("path", ["/api/harvest/routing/run", "/api/harvest/routing/v2/run"])
def test_a_run_starts_only_from_a_preview_of_the_stored_setup(tmp_path, monkeypatch, path):
    """A preview saved without the stored-setup binding (an older page-priced one) never becomes a run, v1 or v2."""
    _root, client = _preview_client(tmp_path, monkeypatch, ONE)
    page_priced = {"preview_id": "p-old", "preview_digest": "d-old", "kind": "harvest_routing", "player": ONE, "blocked": False}
    monkeypatch.setattr(harvest_routes.harvest_evidence, "load_preview", lambda player, preview_id, digest: dict(page_priced))
    from ceres import routes_routing_v2
    monkeypatch.setattr(routes_routing_v2.harvest_evidence, "load_preview", lambda player, preview_id, digest: dict(page_priced))
    answer = client.post(f"{path}?player={ONE}", json={"preview_id": "p-old", "preview_digest": "d-old"})
    assert answer.status_code == 409 and "expired" in answer.text


def test_a_stored_setup_preview_carries_the_binding_a_run_needs(tmp_path, monkeypatch):
    root, client = _preview_client(tmp_path, monkeypatch, ONE)
    document, _ = routing_store.apply_ops(root, ONE, [op(type="add", rule=sale("r-1", quantity="40"))])
    answer = _bound(client, {"etag": routing_store.player_space.etag(document), "rule_ids": ["r-1"]})
    assert answer.status_code == 200, answer.text
    assert answer.json()["setup_etag"] == routing_store.player_space.etag(document)


@pytest.mark.parametrize("extra", [{"routing_run_id": "r" * 32}, {"routing_run_id": "r" * 32, "rules": [sale("r-9", quantity="100")]}])
def test_a_preview_of_an_old_run_is_refused_before_anything_is_read_or_written(tmp_path, monkeypatch, extra):
    """The old screen's preview-after (routes inherited from a run) and run editing (routes from the page) are refused first; the run file is untouched."""
    _root, client = _preview_client(tmp_path, monkeypatch, ONE)
    touched = []
    monkeypatch.setattr(harvest_routes.runs, "locked", lambda *args, **kwargs: touched.append(args) or (_ for _ in ()).throw(AssertionError("read a run")))
    answer = client.post(f"/api/harvest/routing/preview?player={ONE}", json={"phase": "after", "slippage": "2.5", **extra})
    assert answer.status_code == 422 and "stored routing setup" in answer.text and touched == []
