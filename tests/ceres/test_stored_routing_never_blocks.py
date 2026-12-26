""" /  (incident,, then "we only
dropped broken routes from 1 single harvest ... I never wanted to delete root routing setup"): a user's saved routes are their ROOT setup and are never
deleted. Saved routes that fit this harvest come back; routes that do not fit it, or are damaged, are only left out of the screen (and stay stored);
damaged or hostile stored values are ignored without an error and can never block the screen.

 (, ): the root setup now lives on the production server only. These checks run against a stored copy from the production server; the old browser-copy checks
(localStorage reads, writes, other-tab merges) were retired with that code. Every account, region and id here is invented."""
from pathlib import Path

from tests.ceres.vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"

from tests.ceres.test_routing_client import SEED   # a browser-like storage with a signed-in fixture account (and old local copies to purge)

ATLAS = r"""
navigator.locks = { request: async (_n, fn) => fn() };
const sent = [];
let stored = null;
globalThis.fetch = async (url, init = {}) => {
  const path = String(url), method = init.method || 'GET';
  const reply = (status, data, etag) => ({ status, ok: status < 400, json: async () => data, headers: { get: name => (name === 'ETag' ? etag || null : null) } });
  if (path === '/api/auth/session') return reply(200, { account: 'fixture-one' });
  if (path !== '/api/me/routing') return reply(404, {});
  if (method !== 'GET') { sent.push(JSON.parse(init.body)); return reply(503, { detail: 'not in this test' }); }
  return stored ? reply(200, stored, '"g:' + stored.revision + '"') : reply(200, { exists: false });
};
const make = (receipts = []) => createRoutingSetup({ player: 'fixture-one', scope: { kind: 'all' }, regions: [{ region_uid: 'ZZ-TEST-1' }], receipts,
  enabledKinds: ['sale_dec', 'lp_wallet'], signingEnabled: true, onRender: () => {}, isCurrent: () => true });
"""


def _run(body):
    return run_in_module_context("(async () => {\n" + ATLAS + body + "\n})().then(() => process.exit(0), e => { console.error(e && e.stack || e); process.exit(1); });",
                                 entry=STATIC / "routing-setup.js", extra_context_js=SEED)


def test_stored_routes_that_fit_this_harvest_come_back_and_the_others_are_never_removed():
    _run(r"""
stored = { generation: 'g', revision: 3, saved_at: 1000003, payload: { protected_wallet_dec: '12.5', rules: [
  { id: 'r1', kind: 'liquidity', dec_source: 'wallet', source_region: 'ZZ-TEST-1', symbol: 'WOOD', quantity_mode: 'percent', quantity: '100' },
  { id: 'r2', kind: 'liquidity', dec_source: 'wallet', source_region: 'ZZ-TEST-9', symbol: 'GRAIN', quantity_mode: 'percent', quantity: '100' },
  'broken', null, { id: 'r3', kind: 'liquidity', dec_source: 'wallet', source_region: 5, symbol: 7 }], deleted: [] } };
const setup = make();
await setup.load();
const html = setup.html();
if (!html.includes('<strong>1 route</strong>')) throw Error('the stored route that fits this harvest did not come back: ' + html.slice(0, 300));
if (sent.some(body => body.ops.some(op => op.type === 'remove'))) throw Error('a stored route for another region was removed');
setup.detach();
""")


def test_damaged_or_hostile_stored_values_never_break_the_screen():
    for value in ("null", "[]", "42", "'text'", "{ rules: 'x'.repeat(200000) }", "{ rules: [], deleted: 'x', protected_wallet_dec: { a: 1 } }"):
        _run(f"""
stored = {{ generation: 'g', revision: 1, saved_at: 1, payload: {value} }};
const setup = make();
await setup.load();
if (!setup.html().includes('r3-setup')) throw Error('screen did not render');
setup.detach();
""")


def test_atlas_answering_with_garbage_or_not_at_all_never_breaks_the_screen():
    _run(r"""
globalThis.fetch = async () => ({ status: 200, ok: true, json: async () => { throw Error('not json'); }, headers: { get: () => null } });
let setup = make(); await setup.load();
if (!setup.html().includes('r3-setup')) throw Error('a garbled reply broke the screen');
setup.detach();
globalThis.fetch = async () => { throw Error('offline'); };
setup = make(); await setup.load();
if (!setup.html().includes('r3-setup')) throw Error('an unreachable the production server broke the screen');
setup.detach();
""")


def test_pre_harvest_setup_has_one_clear_way_forward():
    """: before the harvest is confirmed the setup says what comes next and offers 'Continue to harvest'; after it, the notice is gone."""
    _run("const html = make().html();\n"
         "if (!html.includes('r3-pre-harvest') || !html.includes('Continue to harvest') || !html.includes('data-hm=\"routing-back\"')) throw Error('no way forward');")
    _run("const html = make(['attempt-1']).html();\nif (html.includes('r3-pre-harvest')) throw Error('notice shown after the harvest');")
