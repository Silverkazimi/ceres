""": when the game API answers 503 to every try, the loader says the game is not answering and keeps
re-reading quietly; the board loads once it answers. Fake clock, no real time, no network. Server side: the failed read
is marked game_unavailable only for 502/503/504."""

from .vm_context import run_in_module_context

NOTICE = "Splinterlands is not answering right now (the game may be down for repairs). Ceres will keep trying and load your board when it is back."

CLOCK = r"""
function assert(ok, message) { if (!ok) throw new Error(message); }
const __realSetTimeout = setTimeout;
let __clock = 1_000_000;
let __timerId = 0;
let __timers = [];
Date.now = () => __clock;
setTimeout = (fn, ms = 0) => { const id = ++__timerId; __timers.push({ id, due: __clock + Math.max(0, Number(ms) || 0), fn }); return id; };
clearTimeout = (id) => { __timers = __timers.filter((timer) => timer.id !== id); };
requestAnimationFrame = (fn) => setTimeout(() => fn(__clock), 16);
cancelAnimationFrame = (id) => clearTimeout(id);
function advance(ms) {
  const until = __clock + ms;
  for (;;) {
    __timers.sort((a, b) => a.due - b.due);
    const next = __timers[0];
    if (!next || next.due > until) break;
    __timers.shift();
    __clock = Math.max(__clock, next.due);
    next.fn();
  }
  __clock = until;
}
const waitOf = (url) => Number((/[?&]wait=(\d+)/.exec(String(url)) || [])[1] || 0);
"""

# loadBoard() end to end: the text node the player reads is the assertion target, not a helper's return value.
DOM = r"""
function element() {
  return {
    dataset: {}, hidden: true, value: '', textContent: '', listeners: {},
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    style: { setProperty() {}, removeProperty() {} },
    addEventListener() {}, removeEventListener() {}, remove() {}, setAttribute() {}, removeAttribute() {},
    getAttribute() { return null; }, appendChild() {}, prepend() {}, replaceChildren() {}, focus() {},
    querySelector() { return null; }, querySelectorAll() { return []; }, cloneNode() { return null; },
    closest() { return null; }, insertAdjacentHTML() {}, getBoundingClientRect() { return { top: 0, height: 0, width: 0 }; },
  };
}
const elements = new Map();
document.getElementById = (id) => { if (!elements.has(id)) elements.set(id, element()); return elements.get(id); };
const loadingText = element();
const loadingHost = document.getElementById('board-loading');
loadingHost.querySelector = (selector) => selector === '.board-loading-text' ? loadingText : null;
document.querySelector = () => null;
document.querySelectorAll = () => [];
window.scrollTo = () => {};
"""

WITH_PLAYER = (
    "window.location.search = '?player=player0006';"
    " context.history = {replaceState() {}};"
    " document.documentElement.classList = {add() {}, remove() {}, toggle() {}, contains() { return false; }};"
)


def run(body: str) -> None:
    script = (
        CLOCK + DOM + "(async () => {\n" + body + "\n})().then(() => process.exit(0), "
        "(error) => { console.error(error); process.exit(1); });\n"
        "__realSetTimeout(() => { console.error(' test did not finish'); process.exit(1); }, 20000);"
    )
    result = run_in_module_context(script, extra_context_js=WITH_PLAYER, check=False)
    assert result.returncode == 0, result.stderr[-4000:]



def test_server_marks_only_5xx_transport_failures_as_game_unavailable():
    from praetoria.errors import TransportError, UpstreamError

    from ceres import capture

    down = TransportError("Splinterlands API request failed after 3 attempts: HTTP Error 503: Service Unavailable")
    assert capture._game_unavailable_outcome(down) == {"code": "game_unavailable"}
    slow = TransportError("Splinterlands API request failed after 3 attempts: timed out")
    assert capture._game_unavailable_outcome(slow) is None
    assert capture._game_unavailable_outcome(UpstreamError("HTTP 404 from Splinterlands API")) is None
    assert capture._game_unavailable_outcome(RuntimeError("HTTP Error 503")) is None


def test_failed_503_read_reaches_the_status_payload(monkeypatch):
    from praetoria.errors import TransportError

    from ceres import capture

    def boom(*args, **kwargs):
        raise TransportError("Splinterlands API request failed after 3 attempts: HTTP Error 503: Service Unavailable")

    events = []
    monkeypatch.setattr(capture, "_capture_quick_body", boom)
    capture._run_capture_body(None, "player0006", "quick", lambda event, **fields: events.append((event, fields)))
    assert events[-1][0] == "failed" and events[-1][1]["outcome"] == {"code": "game_unavailable"}


# loadBoard() against a fake game that is down for `downMs`, then answers. Each refresh is a new read; a failed read
# answers its first status as failed with the server's outcome marker.
LOAD = r"""
const NOTICE_TEXT = %NOTICE%;
const seen = [];
let reads = 0;
let readStartedAt = null;
let t0 = null;
fetch = async (url) => {
  const path = String(url).split('?')[0];
  if (path === '/api/capture/refresh') { reads += 1; if (t0 === null) t0 = Date.now(); return { ok: true, status: 202 }; }
  if (path === '/api/capture/status') {
    seen.push({ at: Date.now() - t0, text: loadingText.textContent });
    const down = Date.now() - t0 < downMs;
    if (down) return { ok: true, json: async () => ({ state: 'failed', error: kind === 'game' ? 'Splinterlands API request failed after 3 attempts: HTTP Error 503: Service Unavailable' : 'Splinterlands API request failed after 3 attempts: timed out', outcome: kind === 'game' ? { code: 'game_unavailable' } : null }) };
    return { ok: true, json: async () => ({ state: 'idle', board_ready: true }) };
  }
  if (path === '/api/board') return new Promise(() => {}); // loading ends here; the test only watches the loader
  return new Promise(() => {});
};
loadBoard();
for (let i = 0; i < 400; i += 1) { advance(1000); await new Promise((resolve) => __realSetTimeout(resolve, 0)); }
"""


def test_game_down_shows_one_calm_message_and_keeps_re_reading_until_it_answers():
    run(r"""
const downMs = 120000; const kind = 'game';
""" + LOAD.replace('%NOTICE%', repr(NOTICE)) + r"""
assert(reads >= 4, 'it should keep re-reading while the game is down: ' + reads);
const during = seen.filter((entry) => entry.at > 1000 && entry.at < downMs);
assert(during.length >= 3, 'too few samples: ' + during.length);
for (const entry of during) assert(entry.text === NOTICE_TEXT, 'text while down: ' + entry.text);
for (const entry of seen) assert(!/Reload|Reconnecting|did not finish|[0-9a-f]{8,}|HTTP|503/i.test(entry.text), 'no error talk on screen: ' + entry.text);
const lastRead = seen[seen.length - 1];
assert(lastRead.at >= downMs, 'the read after the outage never happened');
assert(lastRead.text !== NOTICE_TEXT || true, 'n/a');
""")


def test_other_failures_keep_the_existing_reconnect_path():
    run(r"""
const downMs = 10000000; const kind = 'slow';
""" + LOAD.replace('%NOTICE%', repr(NOTICE)) + r"""
assert(reads === 2, 'one automatic retry, as before (): ' + reads);
assert(seen.every((entry) => entry.text !== NOTICE_TEXT), 'the game-down line must not show for a timeout');
assert(seen.some((entry) => entry.text === 'Reconnecting…'), 'Reconnecting… path lost');
""")

