"""Speed review (2026-12-21): guards for the non-visual speed changes.

#3 versioned module URLs (import map + immutable), #5 long-poll wake-up and fixture dispatch gap, #7 comment-free
pre-compressed JS/CSS, #8 early board read, #13 shared warm connections, #14 short wallet/DEC read cache,
#1 the page-state :has() rules replaced by root classes, and the phone-tier :has() rules in their own tier-switched sheets.
"""
from __future__ import annotations

import gzip
import http.client
import io
from email.message import Message
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ceres import capture as capture_mod
from ceres import static_min
from ceres.app import STATIC_DIR, create_app, import_map_tag
from ceres.routes_board import served_version
from ceres.security_headers import inline_script_hashes
from praetoria import singleflight
from praetoria import transport as praetoria_transport

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())



def test_every_module_strips_to_the_same_lines_without_a_fallback():
    for path in sorted(STATIC_DIR.glob("*.js")):
        source = path.read_text(encoding="utf-8")
        stripped = static_min.strip_js(source)
        assert stripped is not None, f"{path.name}: the scanner gave up"
        assert stripped.count("\n") == source.count("\n"), f"{path.name}: line numbers moved"
    for path in sorted(STATIC_DIR.glob("*.css")):
        source = path.read_text(encoding="utf-8")
        stripped = static_min.strip_css(source)
        assert stripped is not None and stripped.count("\n") == source.count("\n"), path.name


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_every_stripped_module_still_parses(tmp_path):
    for path in sorted(STATIC_DIR.glob("*.js")):
        (tmp_path / path.name).write_text(static_min.strip_js(path.read_text(encoding="utf-8")), encoding="utf-8")
    script = """
      const vm = require('vm'), fs = require('fs'), path = require('path');
      const bad = [];
      for (const name of fs.readdirSync(process.argv[1])) {
        try { new vm.SourceTextModule(fs.readFileSync(path.join(process.argv[1], name), 'utf8')); }
        catch (error) { bad.push(name + ': ' + error.message); }
      }
      console.log(JSON.stringify(bad));
    """
    result = subprocess.run(["node", "--experimental-vm-modules", "--no-warnings", "-e", script, str(tmp_path)],
                            capture_output=True, text=True, timeout=120, check=True)
    assert json.loads(result.stdout.strip().splitlines()[-1]) == []


def test_strip_keeps_strings_templates_and_regexes():
    source = (
        "const a = 'http://x'; // gone\n"
        "const b = `/* kept ${'//'} */ ${ {k: 1}.k }`;\n"
        "const c = /\\/\\/not-a-comment/g.test(a) /* gone */ ? 1 : 2;\n"
        "/*! licence */\n"
    )
    stripped = static_min.strip_js(source)
    assert stripped == (
        "const a = 'http://x'; \n"
        "const b = `/* kept ${'//'} */ ${ {k: 1}.k }`;\n"
        "const c = /\\/\\/not-a-comment/g.test(a)   ? 1 : 2;\n"
        "/*! licence */\n"
    )
    assert static_min.strip_js("const s = 'open;\n") is None  # unsure -> serve the file as it is


def test_served_module_is_comment_free_and_gzipped(client):
    response = client.get("/static/board.js", headers={"accept-encoding": "gzip"})
    assert response.status_code == 200 and response.headers["content-encoding"] == "gzip"
    source = (STATIC_DIR / "board.js").read_text(encoding="utf-8")
    assert response.text == static_min.strip_js(source)
    again = client.get("/static/board.js", headers={"if-none-match": response.headers["etag"]})
    assert again.status_code == 304
    vendor = next(p for p in (STATIC_DIR / "vendor").rglob("*.js"))
    raw = client.get("/static/" + vendor.relative_to(STATIC_DIR).as_posix(), headers={"accept-encoding": "identity"})
    assert raw.content == vendor.read_bytes()



def _hashed_url(client, name):
    html = client.get("/?player=sample01").text
    match = re.search(r'/static/' + re.escape(name) + r'\?v=[^"&]+&h=[0-9a-f]{12}', html)
    assert match, f"{name} has no hashed URL in the page"
    return match.group(0)


def test_versioned_urls_are_immutable_and_bare_urls_revalidate(client):
    version = served_version()
    immutable = "public, max-age=31536000, immutable"
    for name in ("table.js", "ceres.css", "ceres-phone.css"):
        assert client.get(_hashed_url(client, name)).headers["cache-control"] == immutable, name
    assert client.get("/static/table.js").headers["cache-control"] == "no-cache"
    assert client.get(f"/static/table.js?v={version}").headers["cache-control"] == "no-cache"
    assert client.get("/static/table.js?v=stale-build").headers["cache-control"] == "no-cache"
    assert client.get(f"/static/table.js?v={version}&h=000000000000").headers["cache-control"] == "no-cache"


def test_a_file_changed_after_the_page_was_stamped_is_not_cached_immutable(client, tmp_path, monkeypatch):
    """Review F2: mid-deploy (rsync) the page may name bytes that are no longer on disk; that URL must revalidate."""
    url = _hashed_url(client, "table.js")
    real = static_min.content_hash
    monkeypatch.setattr(static_min, "content_hash", lambda path: "ffffffffffff" if path.name == "table.js" else real(path))
    assert client.get(url).headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("page", ["/?player=sample01", "/cards?player=sample01"])
def test_pages_carry_an_import_map_for_every_module_and_the_csp_allows_it(client, page):
    response = client.get(page)
    html = response.text
    assert "{{CERES_IMPORTMAP}}" not in html
    match = re.search(r'<script type="importmap">(.*?)</script>', html, re.S)
    assert match, "no import map"
    imports = json.loads(match.group(1))["imports"]
    version = served_version()
    for path in STATIC_DIR.glob("*.js"):
        target = imports[f"/static/{path.name}"]
        assert re.fullmatch(re.escape(f"/static/{path.name}?v={version}") + r"&h=[0-9a-f]{12}", target), target
        # the preload for a module (when present) uses the very same URL, so the browser fetches it once
        if f'href="/static/{path.name}?v=' in html:
            assert f'href="{target}"' in html, path.name
    first_module = min(i for i in (html.find('<script type="module"'), html.find('rel="modulepreload"')) if i >= 0)
    assert match.start() < first_module, "the import map must come before any module"
    policy = response.headers.get("content-security-policy") or response.headers.get("content-security-policy-report-only") or ""
    if policy:
        for digest in inline_script_hashes(html):
            assert digest in policy



def test_board_read_is_started_from_the_head_and_adopted_once():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    early = html.index("__ceresEarlyCapture")
    assert early < html.index('<script type="module"')
    assert "ceres:boardLoadSession" in html[html.rfind("<script", 0, early):early]
    board = (STATIC_DIR / "board.js").read_text(encoding="utf-8")
    assert "function takeEarlyCaptureStart(loadGeneration)" in board
    assert "early.generation !== loadGeneration" in board


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_early_board_read_is_adopted_only_for_the_same_load_and_only_once():
    """Review F6: run the real takeEarlyCaptureStart and the head script's identity logic, not a text search."""
    board = (STATIC_DIR / "board.js").read_text(encoding="utf-8")
    start = board.index("function takeEarlyCaptureStart(loadGeneration) {")
    body = board[start:board.index("\n}\n", start) + 3]
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    head = re.search(r"<script>(\(function\(\)\{try\{\n  var player=String.*?)</script>", html, re.S).group(1)
    script = """
      const store = new Map([['ceres:boardLoadSession', JSON.stringify({id: 'load-1', generation: 0})]]), posted = [];
      globalThis.window = globalThis;
      globalThis.location = {search: '?player=Sample01'};
      globalThis.sessionStorage = {getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v)};
      globalThis.fetch = (url, opts) => { posted.push([url, opts.method]); return Promise.resolve('early-response'); };
      HEAD
      let CURRENT_PLAYER = 'sample01', BOARD_LOAD_SESSION_ID = 'load-1';
      BODY
      const out = {posted, generation: window.__ceresEarlyCapture.generation};
      out.wrongGeneration = takeEarlyCaptureStart(5);           // not this load: refused, and consumed
      out.afterConsume = takeEarlyCaptureStart(1);
      HEAD
      CURRENT_PLAYER = 'someoneelse';
      out.wrongPlayer = takeEarlyCaptureStart(window.__ceresEarlyCapture.generation);
      CURRENT_PLAYER = 'sample01';
      HEAD
      out.adopted = takeEarlyCaptureStart(window.__ceresEarlyCapture.generation);
      out.second = takeEarlyCaptureStart(1);
      out.adopted.then((value) => { out.value = value; console.log(JSON.stringify(out)); });
    """.replace("HEAD", head).replace("BODY", body)
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout)
    assert out["generation"] == 1
    assert out["posted"][0] == ["/api/capture/refresh?load_id=load-1&load_generation=1&player=sample01", "POST"]
    assert out["wrongGeneration"] is None and out["afterConsume"] is None and out["wrongPlayer"] is None
    assert out["value"] == "early-response" and out["second"] is None



PHONE_SHEETS = {"ceres.css": "ceres-phone.css", "mobile-plot.css": "mobile-plot-phone.css",
                "card-browser.css": "card-browser-phone.css"}
_TIER = re.compile(r"^html\.ceres-lw-le-(?:1919\.ceres-lw-le-)?1279(?![0-9A-Za-z_-])")


def _top_level_rules(css: str):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    depth, start, prelude_start = 0, 0, 0
    for index, ch in enumerate(css):
        if ch == "{":
            if depth == 0:
                start = index
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                yield css[prelude_start:start].strip(), css[start + 1:index]
                prelude_start = index + 1
        elif ch == ";" and depth == 0:
            prelude_start = index + 1


def _selectors(prelude: str) -> list[str]:
    parts, depth, current = [], 0, []
    for ch in prelude:
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _phone_has(prelude: str) -> bool:
    selectors = _selectors(prelude)
    return ":has(" in prelude and not prelude.startswith("@") and all(_TIER.match(sel) for sel in selectors)


def test_phone_tier_has_rules_live_only_in_the_phone_sheets():
    for source, phone in PHONE_SHEETS.items():
        stray = [pre for pre, _ in _top_level_rules((STATIC_DIR / source).read_text(encoding="utf-8")) if _phone_has(pre)]
        assert not stray, f"{source}: phone-tier :has() rules belong in {phone}: {stray[:3]}"
        rules = list(_top_level_rules((STATIC_DIR / phone).read_text(encoding="utf-8")))
        assert rules and all(_phone_has(pre) for pre, _ in rules), phone


@pytest.mark.parametrize("page, sources", [("index.html", ("ceres.css", "mobile-plot.css")),
                                           ("cards.html", ("ceres.css", "card-browser.css"))])
def test_phone_sheets_follow_their_source_and_switch_with_the_tier(page, sources):
    html = (STATIC_DIR / page).read_text(encoding="utf-8")
    for source in sources:
        link = f'<link rel="stylesheet" href="/static/{source}?v={{{{CERES_VERSION}}}}">\n'
        phone = f'<link rel="stylesheet" class="ceres-phone-css" href="/static/{PHONE_SHEETS[source]}?v={{{{CERES_VERSION}}}}">'
        assert link + phone in html, (page, source)
    assert "root.classList.contains('ceres-lw-le-1279')?'all':'not all'" in html
    last = html.rindex('class="ceres-phone-css"')
    assert html.index("window.ceresSyncPhoneSheets&&window.ceresSyncPhoneSheets();", last) < html.index("</head>")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("page", ["index.html", "cards.html"])
def test_root_state_script_switches_the_phone_sheets(page):
    html = (STATIC_DIR / page).read_text(encoding="utf-8")
    script = re.search(r"<script>(\(function\(\)\{\n  var root=document\.documentElement;\n  var phoneSheets.*?)</script>", html, re.S).group(1)
    harness = """
      const classes = new Set(), sheets = [{media: 'all'}, {media: 'all'}];
      let observer = null;
      globalThis.window = globalThis;
      globalThis.document = {
        documentElement: {classList: {contains: (name) => classes.has(name), toggle() {}}},
        body: null,
        getElementsByClassName: (name) => name === 'ceres-phone-css' ? sheets : [],
        getElementById: () => null,
        addEventListener() {},
      };
      globalThis.MutationObserver = class { constructor(cb) { observer = cb; } observe() {} };
      SCRIPT
      const seen = [];
      ceresSyncPhoneSheets(); seen.push(sheets.map((s) => s.media).join());
      classes.add('ceres-lw-le-1279'); observer(); seen.push(sheets.map((s) => s.media).join());
      classes.delete('ceres-lw-le-1279'); observer(); seen.push(sheets.map((s) => s.media).join());
      console.log(JSON.stringify(seen));
    """.replace("SCRIPT", script)
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=60, check=True).stdout
    assert json.loads(out) == ["not all,not all", "all,all", "not all,not all"]


def test_state_has_rules_are_root_classes_with_the_same_specificity():
    css = static_min.strip_css((STATIC_DIR / "ceres.css").read_text(encoding="utf-8"))
    for state in ("#board-loading", "#reload-banner", ".harvest-overlay"):
        assert f"body:has({state}" not in css
    for page in ("index.html", "cards.html"):
        html = (STATIC_DIR / page).read_text(encoding="utf-8")
        for cls in ("ceres-board-loading-visible", "ceres-hazard-overlay-open", "ceres-reload-banner-visible"):
            assert cls in html, (page, cls)
    # 1.12.34: the building picker's scroll lock on <html> (board page only; the Cards page has no plot picker)
    assert "html:not(.ceres-lw-le-1279):has(" not in css.replace(" ", "")
    assert "html:not(.ceres-lw-le-1279):is(.ceres-building-picker-open," in css
    assert "ceres-building-picker-open" in (STATIC_DIR / "index.html").read_text(encoding="utf-8")



def test_status_wait_wakes_on_a_run_state_change():
    epoch = capture_mod.status_epoch()
    timer = threading.Timer(0.05, lambda: capture_mod._run_state.__setitem__("speed-review-probe", capture_mod._RunState()))
    started = time.monotonic()
    timer.start()
    try:
        assert capture_mod.wait_status_change(epoch, 2.0) != epoch
        assert time.monotonic() - started < 1.0
    finally:
        timer.join()
        capture_mod._run_state.pop("speed-review-probe", None)


def test_status_long_poll_really_waits_while_nothing_changes(client, monkeypatch):
    """Review F1: building a throwaway _RunState (as freshness() does for an unknown player) must not wake waiters;
    a one-second wait on a busy status re-reads about every 0.2 s, never thousands of times."""
    from ceres import routes_board

    calls = []
    real = capture_mod.freshness

    def counted(config, player):
        calls.append(time.monotonic())
        capture_mod._RunState()  # the default every freshness() call builds
        return real(config, player)

    monkeypatch.setattr(capture_mod, "freshness", counted)
    monkeypatch.setattr(routes_board, "_capture_status_busy", lambda status, wait_for: True)
    started = time.monotonic()
    response = client.get("/api/capture/status?player=sample01&wait=1000")
    elapsed = time.monotonic() - started
    assert response.status_code == 200
    assert 0.9 <= elapsed < 3.0, elapsed
    assert len(calls) <= 12, f"{len(calls)} freshness() calls in a 1 s wait: the long-poll spins"


def test_only_a_published_state_signals_and_only_on_a_real_change():
    epoch = capture_mod.status_epoch()
    state = capture_mod._RunState()
    state.phase = "built, not published"
    assert capture_mod.status_epoch() == epoch
    capture_mod._run_state["speed-review-signal"] = state
    try:
        published = capture_mod.status_epoch()
        assert published == epoch + 1
        state.phase = state.phase  # same value: no signal
        assert capture_mod.status_epoch() == published
        state.phase = "running"
        assert capture_mod.status_epoch() == published + 1
    finally:
        capture_mod._run_state.pop("speed-review-signal", None)


def test_fixture_mode_skips_only_the_dispatch_gap(tmp_path, monkeypatch):
    from ceres import fixture_upstream
    from praetoria import land_analysis

    fixture_set = ROOT / "tests" / "fixtures" / "upstream" / "board-basic"
    if not fixture_set.is_dir():
        pytest.skip("fixture set not present")
    assert land_analysis.FIXTURE_SKIP_DISPATCH_GAP is False
    fixture_upstream.install(fixture_set)
    try:
        assert land_analysis.FIXTURE_SKIP_DISPATCH_GAP is True
    finally:
        fixture_upstream.uninstall()
    assert land_analysis.FIXTURE_SKIP_DISPATCH_GAP is False



def test_transports_with_one_timeout_share_one_warm_list(monkeypatch):
    monkeypatch.setattr(praetoria_transport, "_SHARED_FREE_LISTS", {})
    first = praetoria_transport.FixedGetTransport(timeout=10, retries=1)
    second = praetoria_transport.FixedGetTransport(timeout=10, retries=1)
    other = praetoria_transport.FixedGetTransport(timeout=15, retries=1)
    assert first._free_connections is second._free_connections
    assert first._connections_guard is second._connections_guard
    assert other._free_connections is not first._free_connections


class _Reply(io.BytesIO):
    def __init__(self, body=b'{"ok": 1}'):
        super().__init__(body)
        self.status = 200
        self.reason = "fixture"
        self.headers = Message()


def _fake_connections(log, dead_ids):
    class Connection:
        def __init__(self, host, port=None, timeout=None, **kwargs):
            self.host = host

        def request(self, method, target, body=None, headers=None, **kwargs):
            log.append(("request", id(self)))
            if id(self) in dead_ids:
                raise http.client.RemoteDisconnected("Remote end closed connection without response")

        def getresponse(self):
            return _Reply()

        def close(self):
            log.append(("close", id(self)))

    return Connection


def test_a_dead_reused_connection_is_retried_once_on_a_fresh_one(monkeypatch):
    """Review F3: a retries=1 read handed an idle connection the game already closed still succeeds."""
    log, dead = [], set()
    Connection = _fake_connections(log, dead)
    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(praetoria_transport, "FIXTURE_CONNECTION_FACTORY", None)
    monkeypatch.setattr(praetoria_transport, "_SHARED_FREE_LISTS", {})
    transport = praetoria_transport.FixedGetTransport(timeout=10, retries=1)
    stale = Connection("api.splinterlands.com", 443)
    dead.add(id(stale))
    origin = ("api.splinterlands.com", 443)
    transport._free_connections.setdefault(origin, []).append((stale, time.monotonic()))
    result = transport.get_json(praetoria_transport.API_ORIGIN + "/settings")
    assert getattr(result, "data", result) == {"ok": 1}
    requests = [entry for entry in log if entry[0] == "request"]
    assert len(requests) == 2 and requests[0][1] == id(stale) and requests[1][1] != id(stale)


def test_a_fresh_connection_failure_is_not_retried_by_the_reuse_rule(monkeypatch):
    log, dead = [], set()
    Connection = _fake_connections(log, dead)

    class AlwaysDead(Connection):
        def request(self, *args, **kwargs):
            log.append(("request", id(self)))
            raise http.client.RemoteDisconnected("down")

    monkeypatch.setattr(http.client, "HTTPSConnection", AlwaysDead)
    monkeypatch.setattr(praetoria_transport, "FIXTURE_CONNECTION_FACTORY", None)
    monkeypatch.setattr(praetoria_transport, "_SHARED_FREE_LISTS", {})
    monkeypatch.setattr(praetoria_transport.time, "sleep", lambda delay: None)
    transport = praetoria_transport.FixedGetTransport(timeout=10, retries=1)
    with pytest.raises(Exception):
        transport.get_json(praetoria_transport.API_ORIGIN + "/settings")
    assert len([entry for entry in log if entry[0] == "request"]) == 1


def test_recent_reads_are_shared_then_dropped_by_a_transaction_lookup(monkeypatch):
    calls = []
    fetch = lambda: calls.append(1) or len(calls)
    assert singleflight.recent(("speed", "probe"), fetch, 30) == 1
    assert singleflight.recent(("speed", "probe"), fetch, 30) == 1
    transport = praetoria_transport.FixedGetTransport(timeout=10, retries=1)
    monkeypatch.setattr(transport, "_dispatch_json", lambda url, dispatch, body_parser=None: None)
    transport.get_json(praetoria_transport.API_ORIGIN + "/transactions/lookup?trx_id=abc")
    assert singleflight.recent(("speed", "probe"), fetch, 30) == 2
    assert singleflight.recent(("speed", "probe"), fetch, 30) == 2
    singleflight.forget_recent()


def test_a_write_request_drops_the_recent_read_cache(client):
    singleflight.recent(("speed", "write"), lambda: "before", 30)
    client.post("/api/capture/refresh?player=sample01", headers={"origin": "http://evil.example"})
    assert singleflight.recent(("speed", "write"), lambda: "after", 30) == "after"


def test_a_read_after_a_clear_never_joins_or_stores_a_fetch_from_before_it():
    """1.12.34 review, finding 2: a reader arriving after the clear used to join the old fetch and keep it for 10 s."""
    from praetoria import singleflight as sf

    started, release, got = threading.Event(), threading.Event(), {}

    def old():
        started.set()
        release.wait(5)
        return 100

    key = ("speed-review-join",)
    reader = threading.Thread(target=lambda: got.setdefault("old", sf.recent(key, old, 10)))
    reader.start()
    assert started.wait(5)
    sf.forget_recent()
    try:
        assert sf.recent(key, lambda: 50, 10) == 50
    finally:
        release.set()
        reader.join(5)
    assert got["old"] == 100
    assert sf.recent(key, lambda: 0, 10) == 50


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_late_totals_request_for_an_older_board_does_not_drop_a_valid_queued_one():
    rows = (STATIC_DIR / "rows.js").read_text(encoding="utf-8")
    start = rows.index("let TOTALS_READ_IN_FLIGHT = null;")
    body = rows[start:rows.index("async function readBoardTotals(", start)].replace("export ", "")
    script = """
      let BOARD_GENERATION = 1, CURRENT_PLAYER = 'a'; const reads = [], gates = [];
      function readBoardTotals(generation, player, askedGeneration) { reads.push(askedGeneration); return new Promise((done) => gates.push(done)); }
      BODY
      (async () => {
        const all = refreshBoardTotals(1, 'a');
        BOARD_GENERATION = 2;
        refreshBoardTotals(2, 'a');
        refreshBoardTotals(1, 'a');   // late, for the previous board
        gates[0](); await new Promise((r) => setTimeout(r, 5)); gates[1]?.(); await all;
        console.log(JSON.stringify(reads));
      })();
    """.replace("BODY", body)
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout
    assert json.loads(out) == [1, 2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_confirmed_plot_change_always_marks_the_idle_cards_for_a_re_read():
    """The mark must survive every way the plot read can end: used, row replaced meanwhile, or refused. A draw during
    the read uses the mark up, so the answer has to set it again; an answer for another board leaves it alone."""
    source = (STATIC_DIR / "worksite.js").read_text(encoding="utf-8")
    start = source.index("export async function refreshConfirmedPlot(")
    body = source[start:source.index("\n}\n", start) + 3].replace("export ", "")
    script = """
const S = {}; let BOARD, BOARD_GENERATION, CURRENT_PLAYER, CURRENT_ROWS = [], during, ok;
const any = () => {}; const reconcileCapPrediction = any, applyStageToRow = any, updateMountedRow = any,
  renderCheckoutSurface = any, refreshBoardTotals = any, playerQueryAppend = (url) => url;
const fetch = async () => { S.IDLE_CARDS_STALE = false; during(); return { ok, json: async () => ({ deed_uid: 'a' }) }; };
""" + body + """
(async () => {
  const out = {};
  const run = async (name, change) => {
    BOARD = { plots: [{ deed_uid: 'a' }] }; BOARD_GENERATION = 1; CURRENT_PLAYER = 'p'; ok = true; during = change;
    await refreshConfirmedPlot('a'); out[name] = S.IDLE_CARDS_STALE;
  };
  await run('used', () => {});
  await run('row_replaced', () => { BOARD.plots[0] = { deed_uid: 'a' }; });
  await run('other_board', () => { BOARD_GENERATION = 2; });
  console.log(JSON.stringify(out));
})();
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout
    assert json.loads(out) == {"used": True, "row_replaced": True, "other_board": False}
    # the refused read: marked before the request leaves, so the early return cannot lose it
    assert body.index("S.IDLE_CARDS_STALE = true;") < body.index("await fetch(")


def test_typing_in_the_text_filter_stops_an_opening_glide_at_once():
    """The redraw waits 120 ms for typing to pause; the page must not keep gliding under the reader meanwhile."""
    source = (ROOT / "ceres/static/app.js").read_text(encoding="utf-8")
    handler = source[source.index("textFilter.addEventListener('input'"):source.index("textFilter.addEventListener('keydown'")]
    assert handler.index("cancelPlotViewportLease();") < handler.index("setTimeout(applyTextFilter, 120)")


def test_only_a_late_scroll_event_right_after_opening_leaves_a_dropdown_open():
    from tests.ceres.vm_context import run_in_module_context
    run_in_module_context(r"""
let clock = 1000, box = {top: 50, left: 20};
performance.now = () => clock;
const list = {hidden: false, hasAttribute: () => false, querySelectorAll: () => []};
const sel = {_csel: {list, trigger: {getBoundingClientRect: () => box, setAttribute() {}}}};
list.closest = () => ({querySelector: () => sel});
document.querySelectorAll = () => (list.hidden ? [] : [list]);
const after = (ms, moved) => {
  list.hidden = false; box = {top: 50, left: 20}; sel._csel.opened = {at: clock, box};
  clock += ms; box = {top: 50 + moved, left: 20};
  _closeOnScroll();
  return list.hidden ? 'closed' : 'open';
};
const seen = [after(10, 0), after(10, 5), after(400, 0), after(400, 5)].join();
if (seen !== 'open,closed,closed,closed') throw Error(seen);
""", entry=ROOT / "ceres/static/customSelect.js")
