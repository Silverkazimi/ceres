"""IN-1268 / IN-1284: after a confirmed SPS claim the wallet's Liquid and Staked SPS show the new figures within seconds,
from the claim's own payout, with no reload and no waiting state, however long the game's balance list lags; a failed
claim shows the game's reason at once. : the claimed total shows when the game confirms; the Staked / Liquid split
follows silently when the SPS validator shows the payout (it lags the Hive head 18-30 s; payout at claim + 3, so 27-39 s after
the claim); a disagreeing balance list never replaces the validator figure (logged once on the console).

IN-1269 rule: only the outside world is replaced. Real index.html and static modules, real create_app routes
(/api/wallet, /api/wallet/rewards, /api/wallet/claim/*, /api/confirm/*, /api/op-inclusion), real shared confirmer, listener,
reconciliation and wall-clock timers. Replaced: window.hive_keychain.requestBroadcast, and the game's answers read inside the
server: player balances list, unclaimed rewards, game /settings, transactions lookup, SPS validator (status + payout block),
land reads. Real seconds are used (no fake clock)."""
import json
import os
import socket
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

TX = "1e90ed24f717ff959f967dd7078b42dda57bedc6"
CLAIM_BLOCK = 111744984
OLD = {"DEC": 5597.681, "SPS": 0.0, "SPSP": 444443.509, "VOUCHER": 3280.833}
NEW = {**OLD, "SPS": 50.983, "SPSP": 444597.698}
OUT = Path(os.environ["IN1268_OUT"]) if os.environ.get("IN1268_OUT") else None
BLOCK = json.loads((Path(__file__).parent / "fixtures" / "in1284" / "validator-block-111744986.json").read_text(), parse_float=Decimal)
# real timing, measured on 22 Nov 2026 (work/notes/-sps-no-refresh/cause.md). The claim is on chain when
# the wallet answers (the first check); every figure below is counted from then.
GAME_INDEXES_AFTER_S = 7.0      # the game's lookup knows the claim about 7 s after it is on chain
VALIDATOR_LAG_S = 24.0          # the validator API runs 18-30 s behind the Hive head (24 s = the middle)
PAYOUT_OFFSET = 3               # the payout is in claim block + 3 (Hive +9 s)
VALIDATOR_READ_S = 1.2          # each validator read takes 1.0-1.5 s
PAYOUT_READABLE_S = PAYOUT_OFFSET * 3 + VALIDATOR_LAG_S   # 33 s after the claim
FAIL_REASON = "Test reason from the game"
CONFIRM_BOUND_S = GAME_INDEXES_AFTER_S + 6.0              # the game's answer is on screen within 6 s of the game knowing it
SECONDS_AFTER_WALLET = PAYOUT_READABLE_S + 12.0           # 45 s: the split within 12 s of the validator showing it (60 s window)

KEYCHAIN = """
window.hive_keychain = {
  requestHandshake(cb) { cb && cb(); },
  requestBroadcast(account, ops, key, cb) { window.__kc = (window.__kc || 0) + 1; setTimeout(() => { window.__kc_at = Date.now(); cb({ success: true, result: { id: '%s' } }); }, 200); },
};
""" % TX

SAMPLE = """() => {
  const d = document.querySelector('dialog[open]');
  const rows = d ? [...d.querySelectorAll('.wallet-card p.dec-liquid')].map(e => e.textContent.replace(/\\s+/g, ' ').trim()).filter(t => /^(Liquid|Staked) SPS/.test(t)) : [];
  const flow = d && d.querySelector('.wallet-claim-flow');
  const sps = d && [...d.querySelectorAll('.wallet-card')].find(c => /^SPS/.test(c.querySelector('h3')?.textContent || ''));
  return { rows, heading: flow ? flow.querySelector('h4').textContent.trim() : null,
    text: flow ? [...flow.querySelectorAll('p, li')].map(p => (p.tagName === 'LI' ? [...p.children].map(c => c.textContent.trim()).filter(Boolean).join(' ') : p.textContent).replace(/\\s+/g, ' ').trim()).join(' | ') : null,
    waiting: !!(d && (/Updating/.test(d.textContent) || (sps && sps.querySelector('.spinner')))) };
}"""


class Upstream:
    """The outside world: the game's balance list over time, its transaction lookup, and the SPS validator."""
    def __init__(self, lag, fail=False, list_new=None, indexed_after=None):
        self.lag, self.fail, self.list_new = lag, fail, list_new or NEW
        self.indexed_after = GAME_INDEXES_AFTER_S if indexed_after is None else indexed_after
        self.first_check = self.confirmed_at = self.nonce = None
        self.reads, self.lookups, self.validator = [], [], []

    def account_rows(self, player):
        age = None if self.confirmed_at is None else time.time() - self.confirmed_at
        up = self.lag is not None and age is not None and age >= self.lag
        shown = self.list_new if up else OLD
        self.reads.append((round(time.time() - T0[0], 2), "NEW" if up else "OLD"))
        return [{"player": player, "token": t, "balance": v} for t, v in shown.items()]

    def lookup(self, get_json, tx):
        now = time.time()
        if self.first_check is None: self.first_check = now
        known = now - self.first_check >= self.indexed_after
        self.lookups.append((round(now - T0[0], 2), "known" if known else "not found"))
        if not known:
            return None
        if self.confirmed_at is None: self.confirmed_at = now
        base = {"id": tx, "player": "player0006", "type": "claim_rewards", "data": json.dumps({"app": "ceres", "n": self.nonce}),
                "block_num": CLAIM_BLOCK, "created_date": "2026-11-17T15:13:54.000Z"}
        if self.fail:
            return {**base, "success": False, "error": FAIL_REASON, "result": None}
        return {**base, "success": True, "error": None,
                "result": json.dumps({"balances": [{"type": "land_mining", "token": "SPS", "balance": "205.585"}], "result": [0, 0, 0, 0, 0, None]})}

    def validator_read(self, path, timeout=5):
        """The real validator: /status `last_block` trails the Hive head by VALIDATOR_LAG_S, each read takes 1.2 s."""
        self.validator.append((round(time.time() - T0[0], 2), path))
        time.sleep(min(VALIDATOR_READ_S, timeout))
        if timeout < VALIDATOR_READ_S:
            raise TimeoutError("validator read timed out")
        age = None if self.first_check is None else time.time() - self.first_check
        last = CLAIM_BLOCK - 8 if age is None else CLAIM_BLOCK + int((age - VALIDATOR_LAG_S) // 3)
        if path == "/status":
            return {"status": "running", "last_block": last}
        number = int(path.rsplit("/", 1)[1])
        return BLOCK if number == CLAIM_BLOCK + PAYOUT_OFFSET and number <= last else []


T0 = [time.time()]


@pytest.fixture
def server(monkeypatch, tmp_path):
    os.environ["CERES_DEV_WATCH"] = "0"
    import uvicorn
    from ceres import game_lookup, routes_wallet as rw
    from ceres.app import create_app
    from ceres.config import CeresConfig

    def make(**kw):
        up = Upstream(**kw)
        monkeypatch.setattr(rw, "_balances", up.account_rows)
        monkeypatch.setattr(rw, "_pools", lambda: (_ for _ in ()).throw(RuntimeError("no pools")))  # hides the swap card, as a failed read does
        class Land:
            def __init__(self, *a, **k): pass
            def regional_balances(self, p): return type("R", (), {"data": {"status": "success", "data": []}})()
            def stake_dec_overall(self, p): return type("R", (), {"data": None})()
            def stake_dec_staked(self, p): return type("R", (), {"data": None})()
        monkeypatch.setattr(rw, "LandClient", Land)
        def unclaimed(player):
            done = up.confirmed_at is not None and not up.fail
            return {"rows": [] if done else [{"type": "land_mining", "label": "Land mining", "source": "land", "balance": "205.585"}],
                    "total": "0.000" if done else "205.585", "last_claim_date": None}
        monkeypatch.setattr(rw, "unclaimed_sps", unclaimed)
        monkeypatch.setattr(rw, "_settings", lambda: {"active_auth_ops": []})
        real_op = rw.claim_operation
        def op(player):
            operation, nonce = real_op(player); up.nonce = nonce; return operation, nonce
        monkeypatch.setattr(rw, "claim_operation", op)
        monkeypatch.setattr(game_lookup, "lookup_trx_info", up.lookup)
        try:
            from ceres import claim_payout
            monkeypatch.setattr(claim_payout, "_read", up.validator_read)
        except ImportError:  # versions before IN-1284 (baseline run) have no payout read
            pass
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        root = tmp_path / f"root{port}"; root.mkdir()
        app = create_app(CeresConfig(root=root, host="127.0.0.1", port=port))
        srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
        threading.Thread(target=srv.run, daemon=True).start()
        for _ in range(100):
            try: socket.create_connection(("127.0.0.1", port), 0.2).close(); break
            except OSError: time.sleep(0.1)
        T0[0] = time.time()
        return up, f"http://127.0.0.1:{port}", srv
    servers = []
    def factory(**kw):
        r = make(**kw); servers.append(r[2]); return r
    yield factory
    for s in servers: s.should_exit = True


def has(sample, figures):
    text = " ".join(sample["rows"])
    return all(f"{v:,.3f}" in text for v in figures)


def run_case(server, label, watch, until=None, on_sample=None, **kw):
    """Claims, then samples the drawer every 250 ms for `watch` seconds (or until `until(sample)`)."""
    up, base, _ = server(**kw)
    net, console = [], []
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        pg = b.new_page(viewport={"width": 1280, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
        pg.on("console", lambda m: console.append((round(time.time() - T0[0], 2), m.type, m.text[:400])))
        pg.on("request", lambda r: net.append((round(time.time() - T0[0], 2), r.method, r.url.replace(base, ""))) if "/api/" in r.url else None)
        pg.add_init_script(KEYCHAIN)
        pg.goto(f"{base}/?player=player0006")
        pg.wait_for_function("() => window.__ceresReady && window.__ceresReady.ready === true", timeout=60000)   # start-up (incl. its quiet board re-read) is over before the claim window opens
        pg.evaluate("() => { window.__navmark = 'same-page'; return import('/static/regional-dec.js').then(m => m.openWalletDrawer('SPS')); }")
        pg.wait_for_selector('[data-dec="claim:review"]', timeout=15000)
        before = pg.evaluate(SAMPLE)
        pg.click('[data-dec="claim:review"]'); pg.wait_for_selector('[data-dec="claim:sign"]', timeout=15000)
        loads_before = len(net)
        signed_at = time.time()
        pg.click('[data-dec="claim:sign"]')
        trace, last, shot = [], None, False
        end = time.time() + watch
        while time.time() < end:
            s = pg.evaluate(SAMPLE)
            t = round(time.time() - signed_at, 2)
            if s != last: trace.append((t, s)); last = s
            if OUT and not shot and s["heading"] in ("SPS rewards claimed", "Claim rejected"):
                OUT.mkdir(parents=True, exist_ok=True); shot = True
                pg.screenshot(path=str(OUT / f"{label}-at-confirm-1280.png"))
            if on_sample: on_sample(pg, s, t)
            if until and until(s): break
            pg.wait_for_timeout(250)
        final = pg.evaluate(SAMPLE)
        kc_at = pg.evaluate("() => window.__kc_at || null")
        wallet = round(kc_at / 1000 - signed_at, 2) if kc_at else None
        same_page = pg.evaluate("() => window.__navmark") == "same-page"
        if OUT:
            OUT.mkdir(parents=True, exist_ok=True)
            pg.screenshot(path=str(OUT / f"{label}-1280.png"))
            pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(400)
            pg.screenshot(path=str(OUT / f"{label}-390.png"))
            dom = pg.evaluate("() => document.querySelector('dialog[open] .dec-drawer-panel')?.outerHTML || null")
            (OUT / f"{label}-network.log").write_text(
                "times in s since page start\n" + "\n".join(" ".join(map(str, n)) for n in net)
                + "\n\nUPSTREAM game balance list reads (s since page start): " + json.dumps(up.reads)
                + "\nUPSTREAM game transaction lookups: " + json.dumps(up.lookups)
                + "\nUPSTREAM validator reads: " + json.dumps(up.validator)
                + "\n\nCONSOLE: " + json.dumps(console, indent=1) + "\n")
            (OUT / f"{label}-dom.json").write_text(json.dumps({"seconds_are": "since Sign was clicked", "wallet_answered_at": wallet, "before": before, "trace": trace,
                "final": final, "same_page": same_page, "errors": errs, "drawer_html": dom}, indent=1))
        b.close()
    return {"wallet": wallet, "before": before, "trace": trace, "final": final, "same_page": same_page, "errs": errs, "net": net[loads_before:],
            "console": console, "up": up}


def first(trace, cond):
    return next((t for t, s in trace if cond(s)), None)


def assert_fast_and_steady(res, figures, watch_label):
    trace = res["trace"]
    assert has(res["before"], [OLD["SPS"], OLD["SPSP"]]), res["before"]
    at = first(trace, lambda s: has(s, figures))
    assert at is not None, f"{watch_label}: figures never reached NEW: {res['final']}"
    assert res["wallet"] is not None, "the wallet never answered"
    assert at - res["wallet"] <= SECONDS_AFTER_WALLET, f"{watch_label}: NEW figures only {at - res['wallet']:.2f} s after the wallet answered (bound {SECONDS_AFTER_WALLET} s)"
    confirmed = first(trace, lambda s: s["heading"] == "SPS rewards claimed")
    assert confirmed is not None and confirmed - res["wallet"] <= CONFIRM_BOUND_S, (res["wallet"], confirmed)   # the total at once
    # never a guessed split: the figures change only once the validator shows the payout, never with the confirm
    assert at - res["wallet"] >= PAYOUT_READABLE_S - 1.0, f"{watch_label}: figures at {at - res['wallet']:.2f} s, before the payout was readable"
    split = first(trace, lambda s: "Staked SPS +" in (s["text"] or ""))
    assert split is not None and split >= PAYOUT_READABLE_S - 1.0 + res["wallet"], (split, res["trace"])
    after = [s for t, s in trace if t >= at]
    assert all(has(s, figures) for s in after), "a later read put old figures back"
    assert not any(s["waiting"] for _, s in trace), "a waiting state (Updating… / spinner) was shown"
    assert res["same_page"] and not res["errs"], (res["same_page"], res["errs"])
    dec = [n for n in res["net"] if n[2].startswith("/api/dec")]
    board = [n for n in res["net"] if n[2].startswith("/api/board")]
    assert not dec, f"a drawer reopen ran (/api/dec during the claim): {[n[2] for n in dec]}"
    assert not board, f"a full board load ran (/api/board during the claim): {[n[2] for n in board]}"


def test_list_lags_40_s_and_the_screen_is_right_within_seconds(server):
    res = run_case(server, "lag40", 110, lag=40)   # payout ~33-36 s; quiet reads about 5, 20 and 60 s after it
    assert_fast_and_steady(res, [NEW["SPS"], NEW["SPSP"]], "lag40")
    final = res["final"]
    # the result card lists the payout as figures only: change and new balance per SPS figure, and the delegators' share
    assert "Staked SPS +154.189 444,597.698" in final["text"] and "To SPS delegators 51.395" in final["text"], final
    assert "Liquid SPS +50.983 50.983" in final["text"], final
    assert any(r[1] == "NEW" for r in res["up"].reads), "the reconciliation never read the caught-up list"
    assert not any("SPS reconciliation" in c[2] for c in res["console"])


def test_list_never_updates_and_the_screen_stays_right(server):
    res = run_case(server, "never", 110, lag=None)
    assert_fast_and_steady(res, [NEW["SPS"], NEW["SPSP"]], "never")
    reads = [n for n in res["net"] if n[2].startswith("/api/wallet?")]
    assert 1 <= len(reads) <= 8, reads   # quiet bounded reconciliation (after the confirm, then after the payout), not a poll storm
    asks = [n for n in res["net"] if n[2].startswith("/api/wallet/claim/payout")]
    assert 1 <= len(asks) <= 45, asks   # about once a second until the payout, then no more


def test_failed_claim_shows_the_games_reason_at_once(server):
    res = run_case(server, "failed", 30, until=lambda s: s["heading"] == "Claim rejected", lag=None, fail=True)
    rejected = first(res["trace"], lambda s: s["heading"] == "Claim rejected")
    assert rejected is not None and rejected - res["wallet"] <= CONFIRM_BOUND_S, (res["wallet"], res["trace"])
    assert not any(n[2].startswith("/api/wallet/claim/payout") for n in res["net"]), "a rejected claim asked for a payout"
    assert f"The game rejected this claim: {FAIL_REASON}." in res["final"]["text"], res["final"]
    assert has(res["final"], [OLD["SPS"], OLD["SPSP"]]) and not res["final"]["waiting"]
    assert res["up"].lookups[-1][1] == "known" and len(res["up"].lookups) <= 4   # the check that saw the game's answer was the last


def test_disagreeing_list_does_not_replace_the_validator_figure(server):
    # (maintainer ruling): the list catches up 10 s after the confirm with another liquid figure (51.5). Before the payout
    # the list's own figures show; once the validator payout arrives its figure (50.983) wins and stays; logged once.
    other = {**NEW, "SPS": 51.5}
    res = run_case(server, "disagree", 90, lag=10, list_new=other)
    shown = first(res["trace"], lambda s: has(s, [NEW["SPS"], NEW["SPSP"]]))
    assert shown is not None and shown - res["wallet"] <= SECONDS_AFTER_WALLET, (res["wallet"], res["trace"])
    assert all(has(s, [NEW["SPS"], NEW["SPSP"]]) for t, s in res["trace"] if t >= shown), "the disagreeing list replaced the payout"
    assert has(res["final"], [NEW["SPS"], NEW["SPSP"]]), res["final"]
    logs = [c for c in res["console"] if "[ceres] SPS reconciliation" in c[2]]
    assert len(logs) == 1 and logs[0][1] == "warning", res["console"]
    assert not any(s["waiting"] for _, s in res["trace"])


def test_late_card_retry_still_shows_the_claim_when_the_game_answers_later(server):
    """The game indexes the claim 45 s after the first check. At 'Claim not confirmed' the player presses 'Review claim
    again'; the confirmation still arrives, with the result card and the payout figures."""
    state = {"retried": False}
    def retry(pg, s, t):
        if not state["retried"] and s["heading"] == "Claim not confirmed":
            state["retried"] = True
            if OUT:
                OUT.mkdir(parents=True, exist_ok=True)
                pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(300)
                pg.screenshot(path=str(OUT / "late-card-390.png"))
                pg.set_viewport_size({"width": 1280, "height": 900})
            pg.click('[data-dec="claim:retry"]')
    res = run_case(server, "late-retry", 110, until=lambda s: s["heading"] == "SPS rewards claimed" and "50.983" in " ".join(s["rows"]),
                   on_sample=retry, lag=None, indexed_after=45)
    assert state["retried"], "the late card never appeared"
    assert any(s["heading"] == "Claim not confirmed" for _, s in res["trace"])
    done = first(res["trace"], lambda s: s["heading"] == "SPS rewards claimed")
    assert done is not None, res["final"]
    assert has(res["final"], [NEW["SPS"], NEW["SPSP"]]), res["final"]
    assert "Staked SPS +154.189 444,597.698" in res["final"]["text"], res["final"]
    assert not any(s["waiting"] for _, s in res["trace"]) and not res["errs"]
