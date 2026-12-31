"""Browser: a Runi moved to another plot is signed once, and Changes is empty afterwards without a reload (maintainer's bug of 2026-12-31). Simulated wallet and chain."""
import json

import pytest

from . import board_basic_recording as recording
from .conftest import spawn_live_ceres, wait_for_board
from .stage_harness import changes_result, hide_running_constructions

SOURCE, TARGET = recording.RUNI_SLOT5.uid, recording.ORDINARY.uid
STAGE = """async ([source, target]) => {
  const { stageForSlot, CERES_STAGE } = await import('/static/staging.js'), { S } = await import('/static/state.js');
  const checkout = await import('/static/checkout.js');
  const ref = (await (await fetch(`/api/plots/${source}?player=sample01`)).json()).workers.find(w => Number(w.slot) === 0).asset_ref;
  stageForSlot(target, 'runi', 0, 'stake', ref, null, null, 'Runi', source, null, { ready: true, state: 'ready', ready_at: null }, { asset_ref: ref, name: 'Runi' });
  checkout.renderCheckoutSurface();
  return [ref, CERES_STAGE.length];
}"""


@pytest.fixture(scope="module")
def live_browser():
    with spawn_live_ceres() as (browser, base_url):
        yield browser, base_url


def _preview(route):
    """What the server builds (tests/ceres/test_runi_move.py): the removal on the old plot goes in front of the placement."""
    operations, moves = [], json.loads(route.request.post_data)["moves"]

    def op(deed, side, card):
        body = {"deed_uid": deed, "stake": {"cards": [], "items": []}, "unstake": {"cards": [], "items": []}, "n": f"{len(operations):016x}"}
        body[side]["cards"] = [card]
        operations.append(["custom_json", {"id": "sm_stake_change", "json": json.dumps(body), "required_auths": [], "required_posting_auths": ["sample01"]}])

    for move in moves:
        if move["action"] == "stake":
            op(SOURCE, "unstake", {"card_uid": move["asset_ref"]})
            op(move["deed_uid"], "stake", {"card_uid": move["asset_ref"], "slot": None, "stake_type_uid": "STK-LND-RUNI"})
        else:
            op(move["deed_uid"], "unstake", {"card_uid": move["asset_ref"]})
    chunk = {"operations": operations, "stage_groups": ["runi"], "moves": [{"index": i, "done": True} for i in range(len(moves))]}
    route.fulfill(status=200, content_type="application/json", body=json.dumps({"account": "sample01", "chunks": [chunk], "excluded_moves": [], "parked_worksites": []}))


def test_one_approval_moves_the_runi_and_empties_changes(live_browser, tmp_path):
    browser, base_url = live_browser
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.add_init_script("""window.signed = []; window.hive_keychain = { requestBroadcast: (account, operations, key, callback) => {
      window.signed.push(operations.map(op => JSON.parse(op[1].json))); setTimeout(() => callback({ success: true, result: { id: 'FAKE-TX-' + window.signed.length } }), 25); } };""")
    page.route("**/api/op-preview*", _preview)
    page.route("**/api/op-verify*", lambda route: route.fulfill(status=200, content_type="application/json",
                                                               body=json.dumps({"state": "domain-confirmed", "refreshed_deeds": [SOURCE, TARGET]})))
    hide_running_constructions(page)
    page.goto(f"{base_url}/?player=sample01")
    wait_for_board(page)
    ref, staged = page.evaluate(STAGE, [SOURCE, TARGET])
    assert staged == 1
    page.locator("#checkout-btn").click()
    panel = page.locator("#checkout-panel")
    panel.locator(".op-preview-review").wait_for(timeout=30_000)
    panel.locator("button[data-op-action='confirm']:not([disabled])").wait_for(timeout=30_000)   # drawn and ready, not "Preparing the transaction…"
    assert "Runi" in panel.inner_html() and "72-hour" not in panel.inner_html()
    page.screenshot(path=tmp_path / "before.png")
    panel.locator("button[data-op-action='confirm']").click()
    changes_result(page, "Confirmed")
    page.screenshot(path=tmp_path / "after.png")
    signed = page.evaluate("window.signed")
    assert [[op["deed_uid"] for op in transaction] for transaction in signed] == [[SOURCE, TARGET]]
    assert page.evaluate("async () => (await import('/static/staging.js')).CERES_STAGE.length") == 0, "the change is still listed until a reload"
    assert page.locator("#checkout-count").is_hidden()
    page.close()
