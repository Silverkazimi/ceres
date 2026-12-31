"""IN-1264 / IN-1267: CLIENT-RENDER TEST of the routing window, not a real-path proof.

Round 2 (Aletheia findings 1 and 5): this test intercepts /api/harvest/routing/preview and, in case B, /api/confirm/intent
(page.route), mounts the routing setup with a stand-in for the harvest modal, and stubs only Keychain's requestBroadcast
(the maintainer's Keychain takes head -> envelope -> requestSignTx). It proves what the window SHOWS and which calls the page
makes after a refused begin; it does not prove the real path. The proof of record for the real requestSignTx path through
the real routes is the Eidolon Phase 1 test (feat/in1269-eidolon-fake). The server side of a refused begin is proven in
tests/ceres/test_in1264_unbegun_release.py.

Real: the Ceres server (`ceres.__main__.main` via tests/ceres/in1264_launcher.py), the page, routing-setup/-run/-window, the broadcast gate
and shared confirmer, the confirm router, the v2 run service. Stubbed (outside world only): window.hive_keychain, the Splinterlands/Hive
hosts (fixture set) and the routing PREVIEW answer (quotes come from the game; the launcher seeds the server's own preview store with the
repo's offline preview, so /v2/run, /v2/claim, /v2/attach, /v2/stop and /api/confirm/intent are all the real routes).
The harvest modal's own entry (a confirmed harvest) is replaced by mounting the real routing setup into the same overlay markup, with the
modal's click dispatch for [data-r3] controls."""
import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
playwright = pytest.importorskip("playwright.sync_api")

from tests.ceres import board_basic_recording as _recording  # noqa: E402
from tests.ceres.fixture_live import install_routes, spawn_fixture_ceres  # noqa: E402

SET = _recording.SET_DIR
PLAYER = _recording.PLAYER
LAUNCHER = Path(__file__).with_name("in1264_launcher.py")
FAKE_TX = "ab" * 20   # the server keeps one ledger per run, so each window gets its own id (see _keychain_script)

KEYCHAIN = """
window.__keychain = [];
window.hive_keychain = {
  requestBroadcast(account, operations, authority, callback) {
    window.__keychain.push({ method: 'requestBroadcast', account, authority, operations: JSON.parse(JSON.stringify(operations)) });
    setTimeout(() => callback({ success: true, result: { id: '%s' }, data: { id: '%s' } }), 0);
  },
};
""" 


def _keychain_script(n):
    tx = f"{n:02x}" + FAKE_TX[2:]
    return KEYCHAIN % (tx, tx)

MOUNT = """async ({ preview, player }) => {
  const [{ createRoutingSetup }, { patchRoutingWindow }] = await Promise.all([import('/static/routing-setup.js'), import('/static/routing-window.js')]);
  let el = document.getElementById('harvest-modal-overlay');
  if (!el) {
    el = document.createElement('div'); el.id = 'harvest-modal-overlay'; el.className = 'harvest-overlay';
    el.innerHTML = '<div class="harvest-panel is-r3" role="dialog" aria-modal="true"><header class="hm-headr"><div><h2>Harvest routing</h2></div></header><div class="hm-body"></div><footer class="hm-foot"><span class="hm-btns r3-modal-actions"></span></footer></div>';
    document.body.append(el);
  }
  el.hidden = false;
  const panel = el.querySelector('.harvest-panel'), body = panel.querySelector('.hm-body');
  const kinds = await (await fetch(`/api/harvest/routing/v2/kinds?player=${player}`)).json();
  let setup;
  const render = () => {
    const html = setup.html();
    if (setup.record && patchRoutingWindow(panel.querySelector('.r3-window'), html)) return;
    body.innerHTML = html;
    const actions = panel.querySelector('.r3-actions');
    if (actions) panel.querySelector('.r3-modal-actions').replaceChildren(...actions.content.cloneNode(true).childNodes);
  };
  setup = createRoutingSetup({ player, scope: { kind: 'all' }, regions: [{ region_uid: preview.rules[0].source_region, active: true }],
    receipts: ['attempt-0001'], enabledKinds: kinds.enabled_kinds, offerOnlyKinds: kinds.offer_only_kinds, signingEnabled: kinds.signing_enabled,
    initialRules: preview.rules, onRender: render, isCurrent: () => true });
  el.addEventListener('click', (event) => {   // the harvest modal's own dispatch for the routing controls
    const control = event.target.closest('[data-r3]');
    if (control && control.dataset.r3 !== 'toggle-member') setup.action(control.dataset.r3, control);
  });
  render();
  await setup.load();
  render();
  window.__setup = setup;
}"""


def _text(page, selector):
    return " ".join(page.locator(selector).first.inner_text().split())


def _browser(monkeypatch):
    home = Path.home() / ".cache" / "ms-playwright"
    if home.is_dir():
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(home))


def test_real_routing_sign_refusal_alert_and_stop(tmp_path, monkeypatch):
    if not (SET / "fixture-manifest.json").is_file():
        pytest.skip("board-basic fixture set not recorded")
    _browser(monkeypatch)
    out = Path(os.environ.get("IN1264_OUT", tmp_path / "fix-run"))
    out.mkdir(parents=True, exist_ok=True)
    previews_file = tmp_path / "previews.json"
    env = {"IN1264_PLAYER": PLAYER, "IN1264_PREVIEWS": str(previews_file), "CERES_ROUTING_SALE_DEC": "1", "CERES_HARVEST_ROUTING_SIGNING": "1"}
    log = {"scenarios": {}}
    with spawn_fixture_ceres(SET, extra_env=env, launcher=LAUNCHER) as base, playwright.sync_playwright() as p:
        previews = json.loads(previews_file.read_text(encoding="utf-8"))
        browser = p.chromium.launch()
        used = iter(previews)
        counter = iter(range(1, 100))

        def open_window(width, height, *, refuse_intent=False):
            preview = next(used)
            context = browser.new_context(viewport={"width": width, "height": height})
            page = context.new_page()
            page.add_init_script(_keychain_script(next(counter)))
            install_routes(page, SET)
            # Routes are read only from the signed-in player's own space, so the page gets a login and that stored setup.
            page.add_init_script("sessionStorage.setItem(" + json.dumps(f"ceres:space-session:v1:{PLAYER}") + ", JSON.stringify({ token: 't'.repeat(43), wallet: 'keychain', expires: Date.now() + 3600000 }))")
            stored = {"account": PLAYER, "kind": "routing", "generation": "g", "revision": 1, "saved_at": 1000000,
                      "payload": {"rules": preview["rules"], "deleted": [], "protected_wallet_dec": "0"}}
            page.route("**/api/me/**", lambda route: route.fulfill(status=200, content_type="application/json", body='{"exists": false}'))
            page.route("**/api/me/routing*", lambda route: route.fulfill(status=200, content_type="application/json", headers={"ETag": '"g:1"'}, body=json.dumps(stored)))
            page.route("**/api/auth/session*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"account": PLAYER})))
            calls = []
            page.on("response", lambda r: calls.append({"method": r.request.method, "path": r.url.replace(base, ""), "status": r.status})
                    if "/api/harvest/routing" in r.url or "/api/confirm" in r.url else None)
            page.route("**/api/harvest/routing/preview*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(preview)))
            if refuse_intent:
                page.route("**/api/confirm/intent*", lambda route: route.fulfill(status=422, content_type="application/json", body='{"detail":"Invalid confirmation intent"}'))
            page.goto(f"{base}/?player={PLAYER}", timeout=30_000)
            page.wait_for_function("document.body.innerText.includes('HARVEST/HR')", timeout=90_000)
            page.evaluate(MOUNT, {"preview": preview, "player": PLAYER})
            return page, calls, preview

        def keychain(page):
            return page.evaluate("window.__keychain")

        for width, height in ((1280, 800), (390, 844)):
            tag = str(width)
            # A. the real claim passes the real intent router and Keychain opens once with the claim's own operations.
            page, calls, preview = open_window(width, height)
            try:
                page.locator('[data-r3="start"]:enabled').click(timeout=15_000)
            except Exception as error:
                raise AssertionError(f"Sign never became available; the window shows {page.locator('.r3-setup').inner_text()[:900]!r}; calls {calls}") from error
            page.wait_for_function("window.__keychain.length >= 1", timeout=20_000)
            page.wait_for_selector(".r3-window", timeout=10_000)
            # "Checking Hive and the game" until the first answer, then "Sent; waiting for Hive. Ceres keeps checking": either may be
            # on screen here, depending on how fast that answer came
            page.wait_for_function("/checking/i.test(document.querySelector('.r3-window .r3-summary-status')?.textContent || '')", timeout=20_000)
            sent = keychain(page)
            intent = [c for c in calls if c["path"].startswith("/api/confirm/intent")]
            assert intent and all(c["status"] == 200 for c in intent), calls
            assert len(sent) == 1 and sent[0]["method"] == "requestBroadcast" and sent[0]["authority"] == "Posting", sent
            ops = sent[0]["operations"]
            assert ops and all(op[0] == "custom_json" for op in ops)
            assert all(len(json.loads(op[1]["json"])["n"]) == 24 for op in ops)
            assert not page.locator(".r3-window .r3-run-error").count()
            claim_ops = [c for c in calls if c["path"].startswith("/api/harvest/routing/v2/claim")]
            assert claim_ops and claim_ops[0]["status"] == 200
            shown = _text(page, ".r3-window .r3-summary-status")
            page.screenshot(path=str(out / f"a-signed-{tag}.png"))
            log["scenarios"][f"A-{tag}"] = {"calls": calls, "keychain": sent, "window_after": shown}
            page.context.close()

            # B. the server refuses the intent: a visible alert with the full text, no Keychain, no early release attempt.
            page, calls, preview = open_window(width, height, refuse_intent=True)
            page.locator('[data-r3="start"]').click()
            page.wait_for_selector(".r3-window .r3-run-error[role=alert]", timeout=20_000)
            page.wait_for_timeout(1500)   # time for any follow-up call to show itself
            alert = _text(page, ".r3-window .r3-run-error")
            assert alert.startswith("Signing did not start"), alert
            assert "your wallet was not opened. Nothing was signed or sent." in alert, alert
            assert "Please try again" not in alert, alert                     # round 2 (Aletheia 3): no retry is possible
            assert "frees them once it shows a newer action of yours (any signed action)" in alert, alert   # what the server really does (finding 2, M3)
            assert keychain(page) == []
            assert not [c for c in calls if c["path"].startswith("/api/harvest/routing/v2/unsent")], calls   # not before it can succeed
            assert not [c for c in calls if c["path"].startswith("/api/harvest/routing/v2/reconcile")], calls   # round 2 (Aletheia 7)
            assert not page.locator('[data-r3="retry"]').count()   # no manual recheck control
            assert page.locator(".r3-window .r3-summary-status").inner_text().strip().startswith("Not signed")   # round 2 (Aletheia 4)
            assert "Awaiting wallet" not in page.locator(".r3-window").inner_text()
            assert "Could not record" not in _text(page, ".r3-window .r3-summary-status")
            box = page.locator(".r3-window .r3-run-error").bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 1, box
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(out / f"b-refused-alert-{tag}.png"))
            log["scenarios"][f"B-{tag}"] = {"calls": list(calls), "keychain": keychain(page), "alert": alert}

            # C. Stop: the window says the run stopped, drops the old error and the Stop button.
            page.locator('[data-r3="stop"]').click()
            page.wait_for_selector(".r3-window .r3-stopped", timeout=15_000)
            page.wait_for_function("!document.querySelector('.r3-window .r3-run-error')", timeout=5_000)
            stopped = _text(page, ".r3-window .r3-stopped")
            assert stopped.startswith("Run stopped. Nothing more will be sent."), stopped
            assert "Nothing from this approval was signed or sent." in stopped and "frees them once it shows a newer action of yours (any signed action)" in stopped, stopped
            assert page.locator('[data-r3="stop"]').count() == 0
            assert "Could not record" not in page.locator(".r3-window").inner_text()
            assert [c["status"] for c in calls if c["path"].startswith("/api/harvest/routing/v2/stop")] == [200]
            page.screenshot(path=str(out / f"c-stopped-{tag}.png"))
            log["scenarios"][f"C-{tag}"] = {"calls": list(calls), "stopped": stopped}
            page.context.close()
        browser.close()
    (out / "network-and-keychain-log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
