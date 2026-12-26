""" B1 (browser side): the routing screen reads and writes the production server only. Local routing copies are deleted on load and never shown or uploaded; every
edit is one PATCH change; the status is green only after the production server answered, red within 5 seconds when it did not; Sign waits for pending edits; two screens
of one account show the same revision after a save from either. Every account, region and id here is invented."""
from pathlib import Path

from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"
SEED = r"""
function __fullStorage() {   // a Storage with length and key(), as browsers have (the shared stub has neither)
  const store = new Map();
  return { getItem: k => (store.has(k) ? store.get(k) : null), setItem: (k, v) => { store.set(String(k), String(v)); }, removeItem: k => { store.delete(k); },
    clear: () => store.clear(), key: i => [...store.keys()][i] ?? null, get length() { return store.size; } };
}
const __local = __fullStorage(), __session = __fullStorage();
context.localStorage = window.localStorage = __local; context.sessionStorage = window.sessionStorage = __session;
__local.setItem('ceres:harvest-routing:v1:fixture-one', JSON.stringify({ rules: [{ id: 'local-only', kind: 'sell', destination_symbol: 'DEC', source_region: 'ZZ-TEST-1', symbol: 'WOOD', quantity_mode: 'percent', quantity: '99' }] }));
__local.setItem('ceres:space-synced:v1:fixture-one', '12:abc');
__local.setItem('ceres:routing-v2-members:fixture-one:run-x', '[]');
__local.setItem('ceres:routing-v2-excluded:fixture-one:run-x', '[]');
__local.setItem('ceres:theme', 'dark');
__session.setItem('ceres:space-session:v1:fixture-one', JSON.stringify({ token: 't'.repeat(43), wallet: 'keychain', expires: Date.now() + 3600000 }));
"""

# A small stand-in for the production server's routing store: GET with ETag / 304, PATCH ops with the duplicate rule, a switch to stall or fail.
ATLAS = r"""
const TOKEN = 'Bearer ' + 't'.repeat(43);
const atlas = { revision: 0, rules: [], deleted: [], floor: '0', seen: new Set(), stall: false, fail: 0, calls: [] };
const kindOf = rule => rule.kind === 'liquidity' ? (rule.dec_source === 'wallet' ? 'lp_wallet' : 'lp_sell_half') : 'sale_dec';
const keyOf = rule => [rule.source_region, rule.symbol, kindOf(rule), rule.kind === 'liquidity' ? '' : 'DEC'].join('|');
const doc = () => ({ account: 'fixture-one', kind: 'routing', generation: 'g', revision: atlas.revision, saved_at: 1000000 + atlas.revision,
  payload: { rules: JSON.parse(JSON.stringify(atlas.rules)), deleted: [...atlas.deleted], protected_wallet_dec: atlas.floor } });
const tag = () => '"g:' + atlas.revision + '"';
globalThis.fetch = async (url, init = {}) => {
  const path = String(url), method = init.method || 'GET', headers = init.headers || {};
  const body = init.body ? JSON.parse(init.body) : null;
  atlas.calls.push({ path, method, headers, body });
  const reply = (status, data, etag) => ({ status, ok: status < 400, json: async () => { if (data === undefined) throw Error('no body'); return data; },
    headers: { get: name => (name === 'ETag' ? etag || null : null) } });
  if (path === '/api/auth/session') return reply(200, { account: 'fixture-one' });
  if (path.startsWith('/api/harvest/routing/v2/kinds')) return reply(200, { enabled_kinds: ['sale_dec'] });
  if (path !== '/api/me/routing') return reply(404, {});
  if (headers.Authorization !== TOKEN) return reply(401, {});
  if (atlas.stall) return new Promise((_resolve, reject) => init.signal?.addEventListener('abort', () => reject(Object.assign(Error('aborted'), { name: 'AbortError' }))));
  if (atlas.fail) { atlas.fail -= 1; return reply(503, { detail: 'down' }); }
  if (method === 'GET') {
    if (!atlas.revision) return reply(200, { exists: false });
    return headers['If-None-Match'] === tag() ? reply(304, undefined, tag()) : reply(200, doc(), tag());
  }
  for (const op of body.ops) {
    if (atlas.seen.has(op.op_id)) continue;
    if (op.type === 'add') {
      const twin = atlas.rules.find(rule => keyOf(rule) === keyOf(op.rule));
      if (twin) return reply(409, { detail: 'duplicate', code: 'duplicate', existing_id: twin.id, current: doc() });
      atlas.rules.push(op.rule);
    } else if (op.type === 'set') {
      const rule = atlas.rules.find(item => item.id === op.id);
      if (!rule) return reply(409, { detail: 'removed', code: atlas.deleted.some(t => t.id === op.id) ? 'removed' : 'missing', current: doc() });
      Object.assign(rule, op.fields);
    } else if (op.type === 'remove') { atlas.rules = atlas.rules.filter(rule => rule.id !== op.id); atlas.deleted.push({ id: op.id }); }
    else if (op.type === 'floor') atlas.floor = op.value;
    atlas.seen.add(op.op_id);
  }
  atlas.revision += 1;
  return reply(200, doc(), tag());
};
navigator.locks = { request: async (_n, fn) => fn() };
const listeners = {};
window.addEventListener = (type, fn) => { (listeners[type] ||= []).push(fn); };
window.removeEventListener = (type, fn) => { listeners[type] = (listeners[type] || []).filter(item => item !== fn); };
window.dispatchEvent = (event) => { for (const fn of listeners[event.type] || []) fn(event); return true; };
const make = () => createRoutingSetup({ player: 'fixture-one', scope: { kind: 'all' }, regions: [{ region_uid: 'ZZ-TEST-1' }, { region_uid: 'ZZ-TEST-2' }],
  receipts: [], enabledKinds: ['sale_dec', 'lp_wallet'], signingEnabled: true, onRender: () => {}, isCurrent: () => true });
const status = html => (/<span class="r3-save-state ([^"]*)"[^>]*>([^<]*)<\/span>/.exec(html) || []).slice(1);
const settle = (ms = 20) => new Promise(resolve => setTimeout(resolve, ms));
const sale = (id, symbol) => ({ id, kind: 'sell', destination_symbol: 'DEC', source_region: 'ZZ-TEST-1', symbol, quantity_mode: 'percent', quantity: '25', slippage: '2.5' });
"""


def run(body):
    run_in_module_context("(async () => {\n" + ATLAS + body + "\n})().then(() => process.exit(0), error => { console.error(error && error.stack || error); process.exit(1); });",
                          entry=STATIC / "routing-setup.js", extra_context_js=SEED)


def test_local_routing_copies_are_left_untouched_and_never_shown_the_atlas_copy_is():
    # Owner ruling 20 Dec 2026: old browser copies are ignored, not deleted (nothing lost, nothing local used).
    run(r"""
const before = Object.fromEntries(['ceres:harvest-routing:v1:fixture-one', 'ceres:space-synced:v1:fixture-one', 'ceres:routing-v2-members:fixture-one:run-x', 'ceres:routing-v2-excluded:fixture-one:run-x'].map(key => [key, localStorage.getItem(key)]));
for (const [key, value] of Object.entries(before)) if (value === null) throw Error('an old local routing copy was deleted: ' + key);
if (localStorage.getItem('ceres:theme') !== 'dark') throw Error('an unrelated setting was deleted');
atlas.rules = [sale('stored-1', 'IRON')]; atlas.revision = 4;
const setup = make();
await setup.load();
const html = setup.html();
if (!html.includes('<strong>1 route</strong>') || html.includes('local-only')) throw Error('not the the production server copy: ' + html.slice(0, 300));
if (status(html)[1] !== 'Stored routing, revision 4') throw Error('status: ' + status(html));
for (const [key, value] of Object.entries(before)) if (localStorage.getItem(key) !== value) throw Error('an old local routing copy was changed: ' + key);
if (atlas.calls.some(call => call.method !== 'GET' && JSON.stringify(call.body || {}).includes('local-only'))) throw Error('a local copy was uploaded');
if (atlas.calls.some(call => call.method !== 'GET')) throw Error('loading uploaded something');
if (localStorage.length !== Object.keys(before).length + 1) throw Error('the screen stored routing in the browser');   // the 4 old copies + the theme, nothing new
setup.detach();
""")


def test_every_edit_is_one_patch_change_and_the_status_is_green_only_after_atlas_answered():
    run(r"""
const setup = make();
await setup.load();
setup.action('add');
if (setup.pending !== 1) throw Error('the add did not go out at once');
if (/data-r3="start"[^>]*>/.exec(setup.html()) && !/data-r3="start"[^>]*disabled/.test(setup.html()) && setup.html().includes('data-r3="start"')) throw Error('Sign enabled while pending');
const [tone0, text0] = status(setup.html());
if (/sav/i.test(text0) && !/revision/.test(text0)) throw Error('a "Saving" state was shown: ' + text0);
await settle();
let [tone, text] = status(setup.html());
if (!tone.includes('is-ok') || !/^Saved at \d\d:\d\d:\d\d \(revision 1\)$/.test(text)) throw Error('green after 200: ' + text);
const patch = atlas.calls.filter(call => call.method === 'PATCH');
if (patch.length !== 1 || patch[0].body.ops.length !== 1 || patch[0].body.ops[0].type !== 'add' || !patch[0].body.ops[0].op_id) throw Error('one add op: ' + JSON.stringify(patch));
const id = atlas.rules[0].id;
setup.change('quantity', 0, '40');
setup.setting('protected_wallet_dec', '12');
setup.action('remove', { dataset: { r3Index: '0' } });
await settle(40);
const ops = atlas.calls.filter(call => call.method === 'PATCH').slice(1).map(call => call.body.ops[0]);
if (ops.map(op => op.type).join(',') !== 'set,floor,remove' || ops[0].id !== id || ops[0].fields.quantity !== '40' || ops[2].id !== id) throw Error('ops: ' + JSON.stringify(ops));
if (atlas.rules.length || atlas.floor !== '12' || !setup.html().includes('<strong>0 routes</strong>')) throw Error('not stored');
[tone, text] = status(setup.html());
if (text !== 'Saved at ' + text.slice(9, 17) + ' (revision 4)') throw Error('revision after three changes: ' + text);
setup.detach();
""")


def test_a_change_atlas_does_not_answer_is_red_within_five_seconds_and_the_screen_goes_back_to_the_stored_copy():
    run(r"""
atlas.rules = [sale('stored-1', 'IRON')]; atlas.revision = 2;
const setup = make();
await setup.load();
atlas.stall = true;
const started = Date.now();
setup.change('quantity', 0, '70');
await new Promise(resolve => { const wait = () => setup.pending ? setTimeout(wait, 50) : resolve(); wait(); });
const took = Date.now() - started;
if (took > 5600) throw Error('the red status came after ' + took + ' ms');
let [tone, text] = status(setup.html());
if (!tone.includes('is-bad') || !/^Not saved: .+ did not answer within 5 seconds\./.test(text)) throw Error('timeout status: ' + text);
if (!setup.html().includes('25%')) throw Error('the unsaved 70% is still shown');
atlas.stall = false; atlas.fail = 1;
setup.change('quantity', 0, '60');
await settle();
[tone, text] = status(setup.html());
if (!tone.includes('is-bad') || !/^Not saved: .+ had a problem\./.test(text)) throw Error('5xx status: ' + text);
setup.detach();
""")


def test_a_duplicate_from_another_device_shows_the_stored_route_once_with_an_amber_note():
    run(r"""
const one = make(), two = make();
await one.load(); await two.load();
one.action('add'); await settle();
two.action('add'); await settle();                          // the same first free route, from the other screen
const html = two.html();
if (!html.includes('<strong>1 route</strong>') || !html.includes('Another device already has this route')) throw Error('duplicate: ' + html.slice(0, 400));
if (atlas.rules.length !== 1) throw Error('two routes stored');
one.detach(); two.detach();
""")


def test_two_screens_of_one_account_show_the_same_revision_after_a_save_from_either():
    run(r"""
const one = make(), two = make();
await one.load(); await two.load();
one.action('add'); await settle();
await two.reload();                                         // what the 10 s poll, focus or a page shown again does
if (one.revision !== 1 || two.revision !== 1 || !two.html().includes('<strong>1 route</strong>')) throw Error('device two did not follow: ' + two.revision);
if (!two.html().includes('Changed on another device at')) throw Error('no note on the other device');
two.change('quantity', 0, '35'); await settle();
await one.reload();
if (one.revision !== 2 || two.revision !== 2 || !one.html().includes('35%')) throw Error('device one did not follow: ' + one.revision);
// nothing stored yet has no ETag (as on the production server); once a device holds a version, every check sends it
const polls = atlas.calls.filter(call => call.method === 'GET' && call.headers['If-None-Match']);
if (!polls.length) throw Error('the reload did not send If-None-Match');
const before = atlas.calls.length;
await one.reload();                                         // unchanged: 304, nothing re-rendered from scratch
if (atlas.calls.length !== before + 1 || one.revision !== 2) throw Error('304 path');
one.detach(); two.detach();
""")


def test_without_a_login_the_screen_shows_no_routing_and_asks_to_sign_in():
    run(r"""
sessionStorage.clear?.();
await signOut('fixture-one');
const setup = make();
await setup.load();
const [tone, text] = status(setup.html());
if (!tone.includes('is-bad') || text !== 'Sign in to load your routing' || !setup.html().includes('data-r3="sign-in"')) throw Error('signed out: ' + text);
setup.action('add');
if (atlas.calls.some(call => call.method === 'PATCH') || setup.html().includes('<strong>1 route</strong>')) throw Error('an edit without a login');
setup.detach();
""")


def test_routing_offers_every_regional_harvested_resource_with_a_pool():
    """Owner request 20 Dec 2026: the Land 1.99 resources route like Grain, Wood, Stone and Iron; Research has no pool. Aura has one, but routing does not offer it yet."""
    import subprocess
    from pathlib import Path
    root = Path(__file__).parents[2]
    script = "import('./ceres/static/resources.js').then(m => console.log(m.resourceSymbolsWhere('regional', 'harvestable', 'poolable').join(' ')))"
    symbols = subprocess.run(["node", "-e", script], cwd=root, capture_output=True, text=True, check=True, timeout=60).stdout.split()
    assert symbols == ["GRAIN", "WOOD", "STONE", "IRON", "AURA", "VIRTULIUM", "SEED", "SPARKSTONE", "STORM", "SOUL", "HELIO", "ESSENCE"]
    source = (root / "ceres" / "static" / "routing-setup.js").read_text(encoding="utf-8")
    assert "const SYMBOLS = resourceSymbolsWhere('regional', 'harvestable', 'poolable').filter(symbol => symbol !== 'AURA');" in source
    assert "const HARVEST_ROUTE_RESOURCES = SYMBOLS;" in source
