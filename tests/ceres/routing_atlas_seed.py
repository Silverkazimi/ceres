""" test seam: the routing setup reads its routes from the production server only (GET /api/me/routing), never from the page.

Older setup tests handed their routes to the screen directly (`initialRules`, removed by ). `routing_session_seed(player)`
gives them what a signed-in page has instead: a login session for `player` (the one Ceres login that login-state.js reads when it
loads) and `__atlasRouting(rules)`, which makes the stored routing answer with those routes while every other request still goes
to the test's own fetch stub. Pass it as `extra_context_js`; call `__atlasRouting(rules)` after the test sets its own `fetch`, and
`await setup.load()` before reading the screen. Every account and id here is invented.
"""
from __future__ import annotations

import json


def routing_session_seed(player: str) -> str:
    account = json.dumps(player)
    return r"""
function __fullStorage() {   // a Storage with length and key(), as browsers have (the shared stub has neither)
  const store = new Map();
  return { getItem: k => (store.has(k) ? store.get(k) : null), setItem: (k, v) => { store.set(String(k), String(v)); }, removeItem: k => { store.delete(k); },
    clear: () => store.clear(), key: i => [...store.keys()][i] ?? null, get length() { return store.size; } };
}
context.localStorage = __fullStorage(); context.sessionStorage = __fullStorage();
context.localStorage.setItem('ceres:login:v1', JSON.stringify({ account: %(account)s, wallet: 'keychain', expires: Date.now() + 3600000, latest: Date.now() + 3600000 }));
context.__atlasRouting = (rules, floor = '0') => {
  const before = context.fetch;
  const stored = { account: %(account)s, kind: 'routing', generation: 'g', revision: 1, saved_at: 1000000,
    payload: { rules: JSON.parse(JSON.stringify(rules || [])), deleted: [], protected_wallet_dec: String(floor) } };
  context.fetch = async (url, init = {}) => {
    if (String(url).split('?')[0] === '/api/me/routing' && (init.method || 'GET') === 'GET') {
      return { status: 200, ok: true, json: async () => JSON.parse(JSON.stringify(stored)), headers: { get: name => (name === 'ETag' ? '"g:1"' : null) } };
    }
    return before(url, init);
  };
};
""" % {"account": account}
