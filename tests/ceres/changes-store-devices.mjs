// Two devices of one player against the real server code (started by test_changes_store_client.py). No wallet, no chain.
import assert from 'node:assert/strict';
import { register } from 'node:module';
const [base, token, scenario] = process.argv.slice(2);
// `?dev=a` gives every device its own copy of the module (its own page id); the copies share the login, as two pages of one player do.
register('data:text/javascript,' + encodeURIComponent(`export async function load(url, context, next) {
  return url.includes('/ceres/static/') ? next(url, { ...context, format: 'module' }) : next(url, context); }`));
const memory = new Map([['ceres:login:v2', JSON.stringify({ account: 'alice', wallet: 'hiveauth', expires: Date.now() + 9e7, latest: Date.now() + 9e7 })]]);
const events = new EventTarget();
globalThis.window = globalThis;
globalThis.localStorage = { getItem: k => memory.get(k) ?? null, setItem: (k, v) => memory.set(k, String(v)), removeItem: k => memory.delete(k) };
globalThis.document = { hidden: false, addEventListener() {} };
globalThis.addEventListener = events.addEventListener.bind(events);
globalThis.dispatchEvent = events.dispatchEvent.bind(events);
const net = { ended: false, refuseSaves: false, hold: null, down: false, loseAnswers: 0, log: [] };
const realFetch = globalThis.fetch;
globalThis.fetch = async (path, options = {}) => {
  net.log.push(`${options.method || 'GET'} ${path}`);
  if (path === '/api/auth/session' && net.slowSession) await new Promise(r => setTimeout(r, net.slowSession));
  if (path === '/api/auth/session') return net.ended ? Response.json({ account: null }) : new Response(null, { status: 204 });
  if (net.ended || net.refuseSaves && options.method === 'PATCH') return Response.json({ detail: 'sign in required' }, { status: 401 });
  if (net.down) throw new TypeError('Failed to fetch');
  const response = await realFetch(base + path, { ...options, headers: { ...options.headers, Authorization: `Bearer ${token}`, Origin: base } });
  if (net.hold && options.method === 'PATCH') await net.hold;
  if (net.holdAnswer && options.method === 'POST') { const hold = net.holdAnswer; net.holdAnswer = null; net.answered = response; await hold; }
  if (net.late && path === '/api/me/signing') await new Promise(r => setTimeout(r, net.late));
  if (net.loseAnswers > 0 && options.method !== 'GET') { net.loseAnswers -= 1; await response.arrayBuffer(); throw new TypeError('connection lost'); }
  return response;
};
const device = async name => {
  const module = await import(new URL(`../../ceres/static/changes-store.js?dev=${name}`, import.meta.url));
  const said = [];
  module.onChangesProblem(text => said.push(text));
  await module.readChanges();
  // Every caller hands over what it built the operations from; here that is what the page shows now, unless a scenario says otherwise.
  const askRight = (account, named, ...rest) => module.askRight(account, { reviewed: module.reviewed([...(named.ids || []), ...(named.stays || [])]), ...named }, ...rest);
  return { ...module, askRight, said, put: (id, data) => module.editChanges('alice', [{ id, data }]), list: kind => module.changesOf(kind, 'alice') };
};
const order = qty => ({ deedUid: 'D-1', body: { symbol: 'WOOD', qty } });
const operations = n => [['custom_json', { id: 'sm_place_work_order', required_auths: ['alice'], required_posting_auths: [], json: JSON.stringify({ plot_id: 9, symbol: 'WOOD', qty: 5, n }) }]];
const TX = 'ab'.repeat(20);
const refusal = async promise => { try { await promise; } catch (error) { return error; } throw new Error('was not refused'); };

const login = await import(new URL('../../ceres/static/login-state.js', import.meta.url));
const logIn = () => { net.ended = false; login.setLogin({ account: 'alice', wallet: 'keychain', expires: Date.now() + 9e7, latest: Date.now() + 9e7 }); };
const logEnds = () => { net.ended = true; login.setLogin(null, { ended: true }); };
const until = async (test, what) => { for (let n = 0; n < 400; n += 1) { if (test()) return; await new Promise(r => setTimeout(r, 20)); } throw new Error(`never: ${what}`); };
const scenarios = {
  async ended() {   // the save meets the end of the login: it waits, and goes out once after the next login
    const a = await device('a'), b = await device('b'); a.startChanges();
    await a.put('o:1', order(5));
    net.ended = true;
    const results = [a.put('o:1', order(6)), a.put('o:2', order(1))];
    await until(() => a.waitsForLogin('alice') && a.stagingBlocked('alice') === 'login', 'the login ended');
    assert.equal(login.loginHasEnded('alice'), true); assert.deepEqual(a.list('o'), []);
    assert.equal(await a.put('o:3', order(1)), false);              // a new click is not staged without a login
    assert.equal(await Promise.race([Promise.all(results), new Promise(r => setTimeout(r, 100, 'waits'))]), 'waits');
    logIn();
    assert.deepEqual(await Promise.all(results), [true, true]);
    await b.readChanges();
    assert.deepEqual(b.list('o').map(item => [item.key, item.data.body.qty]), [['1', 6], ['2', 1]]);
    assert.equal(a.waitsForLogin('alice'), false); assert.deepEqual(a.said, []);
  },
  async endedOther() {   // another player logs in on this page: nothing of the first one is sent or shown
    const a = await device('a'); a.startChanges();
    net.ended = true; a.put('o:1', order(6));
    await until(() => a.waitsForLogin('alice'), 'kept');
    net.ended = false; const before = net.log.length;
    login.setLogin({ account: 'bob', wallet: 'keychain', expires: Date.now() + 9e7 });
    await new Promise(r => setTimeout(r, 300));
    assert.equal(net.log.slice(before).some(line => line.startsWith('PATCH')), false); assert.deepEqual(a.changesOf('o', 'bob'), []);
    logIn(); await until(() => a.list('o').length === 1 && !a.waitsForLogin('alice'), 'sent for alice');
  },
  async endedMidway() {   // it did arrive, but the login ended before the answer; an edit made after it stands on it
    const a = await device('a'), b = await device('b'); a.startChanges();
    await a.put('o:1', order(5));
    let release; net.hold = new Promise(r => { release = r; });
    const first = a.put('o:1', order(6)), added = a.put('o:2', order(2));
    await until(() => net.log.filter(line => line.startsWith('PATCH')).length === 2, 'sent');
    const newer = a.put('o:1', order(7));
    await new Promise(r => setTimeout(r, 200));
    logEnds(); net.hold = null; release(); await new Promise(r => setTimeout(r, 50));
    logIn();
    assert.deepEqual(await Promise.all([first, added, newer]), [true, true, true]);
    await b.readChanges(); assert.deepEqual(b.list('o').map(item => item.data.body.qty), [7, 2]); assert.deepEqual(a.said, []);
  },
  async endedGone() {   // the other device took the order away meanwhile: a waiting edit never brings it back
    const a = await device('a'), b = await device('b'); a.startChanges();
    await a.put('o:1', order(5));
    let release; net.hold = new Promise(r => { release = r; });
    a.put('o:1', order(6));
    await until(() => net.log.filter(line => line.startsWith('PATCH')).length === 2, 'sent');
    const newer = a.put('o:1', order(7));
    await new Promise(r => setTimeout(r, 200));
    logEnds(); net.hold = null; release(); await new Promise(r => setTimeout(r, 50));
    net.ended = false; a.startChanges();
    const other = await realFetch(`${base}/api/me/changes`, { headers: { Authorization: `Bearer ${token}` } }).then(r => r.json());
    const gone = await realFetch(`${base}/api/me/changes`, { method: 'PATCH', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', 'X-Ceres-Request': '1' },
      body: JSON.stringify({ ops: [{ op_id: 'other-device-0001', id: 'o:1', version: other.changes[0].version, type: 'remove', why: 'undone' }] }) });
    assert.equal(gone.status, 200, await gone.text());
    logIn();
    assert.equal(await newer, false); await b.readChanges(); assert.deepEqual([a.list('o'), b.list('o')], [[], []]);
    assert.match(a.said[0], /removed or signed on your other device/);
  },
  async endedRefused() {   // the login stands but the save is refused: tried once more, then the player is told
    const a = await device('a'); a.startChanges();
    net.refuseSaves = true;
    assert.equal(await a.put('o:1', order(6)), false);
    assert.equal(net.log.filter(line => line.startsWith('PATCH')).length, 2); assert.deepEqual(a.said, ['Not saved. Log in again.']);
    net.refuseSaves = false; assert.equal(await a.put('o:1', order(6)), true);
  },
  async endedSigning() {   // the login ends while the wallet is open
    const a = await device('a'), b = await device('b'); a.startChanges();
    await a.put('o:1', order(5)); await a.put('o:2', order(5));
    const sent = await a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'signs');
    assert.equal(await a.maySend('alice', sent, TX, Date.now() / 1000 + 600), 'ok');
    const declined = await a.askRight('alice', { ids: ['o:2'] }, operations('F6g7H8i9J0'), 'signs');
    logEnds();
    assert.equal(await a.maySend('alice', declined, 'cd'.repeat(20), Date.now() / 1000 + 600), 'away');   // nothing leaves without Atlas
    a.endRight(sent, 'placed', TX); a.endRight(declined, 'not_sent');
    await new Promise(r => setTimeout(r, 200));
    logIn();
    await until(() => a.list('o').length === 1 && a.signingOf('o:2') === null, 'Atlas heard both outcomes');
    await b.readChanges(); assert.deepEqual(b.list('o').map(item => item.key), ['2']); assert.equal(b.signingOf('o:2'), null);
    await b.endRight(await b.askRight('alice', { ids: ['o:2'] }, operations('K1l2M3n4O5'), 'signs'), 'not_sent');
  },
  async endedAway() {   // review 29 Dec 2026: logged in again but Atlas is away. What was finished meanwhile is never offered on the other device again
    const a = await device('a'), b = await device('b'); a.startChanges();
    const id = `p:WOOD|${TX}`, plan = { tx_id: TX, region: 'R-1', rest: 5, dec: 3 };
    logEnds();
    const added = a.editChanges('alice', [{ id, data: plan }], { keep: true });
    net.down = true; logIn();
    await until(() => a.stagingBlocked('alice') === 'away', 'away');
    assert.equal(a.waitsForLogin('alice'), true);                    // so the wallet stays closed for it (wallet-lp.js, signIntent)
    const done = a.editChanges('alice', [{ id, data: null }], { keep: true });
    assert.equal(await a.editChanges('alice', [{ id: `p:IRON|${TX}`, data: plan }], { keep: true }), false);   // a new one says at once that it is not saved
    net.down = false; await a.readChanges();
    assert.deepEqual(await Promise.all([added, done]), [true, true]);
    await b.readChanges(); assert.deepEqual([a.list('p'), b.list('p')], [[], []]);
  },
  async endedPlaced() {   // the end of something this page still holds the right for waits for that right, without a wrong message
    const a = await device('a'), b = await device('b'); a.startChanges();
    const id = `p:WOOD|${TX}`;
    await a.put(id, { tx_id: TX, region: 'R-1', rest: 5, dec: 3 });
    const right = await a.askRight('alice', { ids: [id] }, operations('A1b2C3d4E5'), 'signs');
    logEnds(); net.late = 60;
    a.endRight(right, 'placed', TX);
    const done = a.editChanges('alice', [{ id, data: null }], { keep: true });
    await new Promise(r => setTimeout(r, 100));
    logIn(); assert.equal(await done, true); assert.deepEqual(a.said, []);
    await b.readChanges(); assert.deepEqual(b.list('p'), []);
  },
  async endedTwice() {   // the same change edited twice while the end of the login is not known yet: both promises end
    const a = await device('a'), b = await device('b'); a.startChanges();
    await a.readChanges(); await new Promise(r => setTimeout(r, 100));   // the reads of the start are over
    net.refuseSaves = true; net.slowSession = 150;
    const first = a.put('o:1', order(6));
    await until(() => a.waitsForLogin('alice'), 'kept');
    const second = a.put('o:1', order(7));
    await new Promise(r => setTimeout(r, 60));
    net.refuseSaves = false;
    assert.deepEqual(await Promise.race([Promise.all([first, second]), new Promise(r => setTimeout(r, 3000, 'never'))]), [true, true]);
    await b.readChanges(); assert.equal(b.list('o')[0].data.body.qty, 7);
  },
  async endedConflict() {   // the other device staged the same card meanwhile: only that move is dropped, the orders are saved
    const a = await device('a'), b = await device('b'); a.startChanges();
    const move = (deed, slot) => ({ action: 'stake', asset_ref: 'C-1', deed_uid: deed, group_id: 'worker', slot_index: slot });
    net.ended = true;
    const results = [a.put('m:D-1|worker|0', move('D-1', 0)), a.put('o:1', order(1)), a.put('o:2', order(2))];
    await until(() => a.stagingBlocked('alice') === 'login', 'ended');
    const taken = await realFetch(`${base}/api/me/changes`, { method: 'PATCH', headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', 'X-Ceres-Request': '1' },
      body: JSON.stringify({ ops: [{ op_id: 'other-device-0002', id: 'm:D-2|worker|1', version: 0, type: 'set', data: move('D-2', 1) }] }) });
    assert.equal(taken.status, 200);
    logIn();
    assert.deepEqual(await Promise.all(results), [false, true, true]);
    assert.deepEqual(a.said, ['This card is already staged on another plot or slot.']);
    await b.readChanges(); assert.equal(b.list('o').length, 2); assert.deepEqual(b.list('m').map(item => item.key), ['D-2|worker|1']);
  },
  async endedLate() {   // an answer for alice arrives when bob is logged in: he never sees her changes, and her wallet is not opened
    const a = await device('a'); a.startChanges();
    await a.put('o:1', order(5));
    let release; net.holdAnswer = new Promise(r => { release = r; });
    const asked = refusal(a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'signs'));
    await until(() => net.answered, 'granted');
    net.ended = true; login.setLogin({ account: 'bob', wallet: 'keychain', expires: Date.now() + 9e7 });
    release(); const error = await asked;
    assert.match(error.message, /Log in to sign\. Nothing was sent/); assert.equal(error.broadcasted, false); assert.deepEqual(a.changesOf('o', 'bob'), []);
    logIn(); await until(() => a.list('o').length === 1 && a.signingOf('o:1') === null, 'the right was given back');
  },
  async endedResult() {   // half of a pool deposit was paid while nobody was logged in
    const a = await device('a'), b = await device('b'); a.startChanges();
    const id = `p:WOOD|${TX}`, plan = { tx_id: TX, region: 'R-1', rest: 5, dec: 3 };
    logEnds();
    const added = a.editChanges('alice', [{ id, data: plan }], { keep: true });
    assert.equal(a.waitsForLogin('alice'), true);
    logIn(); assert.equal(await added, true); await b.readChanges(); assert.equal(b.list('p').length, 1);
    logEnds(); const done = a.editChanges('alice', [{ id, data: null }], { keep: true });
    logIn(); assert.equal(await done, true); await b.readChanges(); assert.equal(b.list('p').length, 0);
  },
  async shared() {
    const a = await device('a'), b = await device('b');
    assert.equal(await a.put('o:1', order(5)), true);
    assert.deepEqual(b.list('o'), []);
    await b.readChanges();
    assert.equal(b.list('o')[0].data.body.qty, 5);
    await b.put('o:1', order(7)); await a.readChanges();
    assert.equal(a.list('o')[0].data.body.qty, 7);
    a.put('o:1', null); assert.deepEqual(a.list('o'), []);       // drawn at once
    assert.equal(await a.put('o:2', order(1)), true);
    await b.readChanges();
    assert.deepEqual(b.list('o').map(item => item.key), ['2']);
  },
  async settled() {   // card moves and an upgrade plan read the game's answer themselves
    const a = await device('a'), b = await device('b');
    for (const id of ['o:1', 'o:2', 'o:3']) await a.put(id, order(5));
    const ask = (n, ids) => a.askRight('alice', { ids }, operations(n), 'signs');
    await ask('Settled001', ['o:1']);
    a.settleRight(operations('Another001'), 'placed', TX);   // somebody else's transaction ends nothing
    await new Promise(r => setTimeout(r, 100));
    await b.readChanges(); assert.equal(b.signingOf('o:1').state, 'open');
    a.settleRight(operations('Settled001'), 'placed', TX);
    await ask('Settled002', ['o:2', 'o:3']);
    a.settleRight(operations('Settled002'), 'refused', TX);   // the game took only o:2
    assert.equal(await a.put('o:2', null), true);
    await b.readChanges();
    assert.deepEqual(b.list('o').map(item => item.key), ['3']); assert.equal(b.signingOf('o:3'), null); assert.deepEqual(a.list('o').map(item => item.key), ['3']);
  },
  async rapid() {   // many quick edits of one change: the last one wins and none is refused
    const a = await device('a'), b = await device('b');
    let last;
    for (let qty = 1; qty <= 40; qty += 1) { last = a.put('o:1', order(qty)); if (qty % 7 === 0) await new Promise(r => setTimeout(r, 4)); }
    assert.equal(await last, true); assert.deepEqual(a.said, []);
    await b.readChanges(); assert.equal(b.list('o')[0].data.body.qty, 40);
    a.put('o:1', null); a.put('o:9', order(1)); await a.put('o:9', null); await a.readChanges(); await b.readChanges();
    assert.deepEqual(b.list('o'), []);
  },
  async conflict() {
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5)); await b.readChanges();
    await a.put('o:1', order(6));
    assert.equal(await b.put('o:1', order(9)), false);
    assert.match(b.said[0], /changed on your other device/); assert.equal(b.list('o')[0].data.body.qty, 6);
    // One refused change never takes the others of the same moment with it.
    await a.put('o:1', order(8));
    const [bad, good] = await Promise.all([b.put('o:1', order(9)), b.put('o:2', order(3))]);
    assert.equal(bad, false); assert.equal(good, true);
  },
  async away() {
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5));
    net.down = true;
    const started = Date.now();
    assert.equal(await a.put('o:1', order(6)), false);
    assert.ok(Date.now() - started < 6000, 'more than 5 seconds');
    assert.deepEqual(a.said, ['Not saved. Atlas cannot be reached.']);
    assert.equal(a.list('o')[0].data.body.qty, 5);                 // nothing pretends to be saved
    assert.equal(a.stagingBlocked('alice'), 'away');
    assert.match((await refusal(a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'signs'))).message, /Nothing was sent. Atlas cannot be reached/);
    net.down = false; await a.readChanges();
    assert.equal(a.stagingBlocked('alice'), ''); assert.equal(await a.put('o:1', order(6)), true);
    net.loseAnswers = 1;                                             // saved, but the answer was lost: the repeat counts once
    assert.equal(await a.put('o:3', order(1)), true); await b.readChanges(); assert.equal(b.list('o').length, 2);
  },
  async sign() {
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5)); await b.readChanges();
    const asks = await Promise.allSettled([a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'signs'), b.askRight('alice', { ids: ['o:1'] }, operations('F6g7H8i9J0'), 'signs')]);
    assert.deepEqual(asks.map(item => item.status).sort(), ['fulfilled', 'rejected']);
    const lost = asks.find(item => item.status === 'rejected').reason;
    assert.equal(lost.broadcasted, false); assert.match(lost.message, /Being signed on another device/);
    const [winner, other] = asks[0].status === 'fulfilled' ? [a, b] : [b, a];
    const right = asks.find(item => item.status === 'fulfilled').value;
    await other.readChanges();
    assert.equal(other.signingOf('o:1').mine, false); assert.equal(winner.signingOf('o:1').mine, true);
    assert.equal(await other.put('o:1', null), false);                // nobody edits what is being signed
    const later = winner.put('o:1', null);                            // the page's own clean-up waits for the outcome
    assert.equal(await winner.maySend('alice', right, TX, Date.now() / 1000 + 600), 'ok');
    assert.equal(await winner.maySend('alice', right, TX, Date.now() / 1000 + 600), 'ok');
    await winner.endRight(right, 'placed', TX);
    assert.equal(await later, true); await other.readChanges();
    assert.deepEqual([winner.list('o'), other.list('o')], [[], []]);
    assert.match((await refusal(other.askRight('alice', { ids: ['o:1'] }, operations('K1l2M3n4O5'), 'signs'))).message, /removed or signed/);
  },
  async declined() {
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5)); await b.readChanges();
    const right = await a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'signs');
    const edit = a.put('o:1', order(6));
    await a.endRight(right, 'not_sent');
    assert.equal(await edit, true);
    assert.equal(await a.maySend('alice', right, TX, Date.now() / 1000 + 600), 'refused');   // a late signature never leaves
    await b.readChanges(); assert.equal(b.list('o')[0].data.body.qty, 6);
    await b.endRight(await b.askRight('alice', { ids: ['o:1'] }, operations('F6g7H8i9J0'), 'signs'), 'not_sent');
  },
  async changed() {   // operations built from what the player saw are never signed for something else
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5)); await a.put('o:2', order(5));
    const seen = a.reviewed(['o:1']), gone = a.reviewed(['o:2']), nothing = a.reviewed(['b:D-9']);
    await b.readChanges(); await b.put('o:1', order(500)); await b.put('o:2', null); await a.readChanges();
    assert.match((await refusal(a.askRight('alice', { ids: ['o:1'], reviewed: seen }, operations('A1b2C3d4E5'), 'signs'))).message, /changed on your other device/);
    assert.match((await refusal(a.askRight('alice', { ids: ['o:2'], reviewed: gone }, operations('A1b2C3d4E5'), 'signs'))).message, /removed or signed/);
    assert.match((await refusal(a.askRight('alice', { ids: ['o:1'], reviewed: undefined }, operations('A1b2C3d4E5'), 'signs'))).message, /Look at it again/);
    assert.deepEqual(a.stagedInReview(nothing), {});
    assert.deepEqual(a.stagedInReview(gone), { staged: { ids: ['o:2'], reviewed: gone } });   // it disappeared: the signing still has to ask, and is refused
    assert.throws(() => a.stagedInReview({ 'o:1': null }), /changed on your other device/);        // it appeared meanwhile
    // The page's own note about an earlier signing is not another order.
    const mine = a.reviewed(['o:1']); await a.put('o:1', { ...order(500), unanswered: true });
    await a.endRight(await a.askRight('alice', { ids: ['o:1'], reviewed: mine }, operations('A1b2C3d4E5'), 'signs'), 'not_sent');
  },
  async steps() {   // a replaced card: its unstake goes in one transaction, its stake in the next one
    const a = await device('a'), b = await device('b');
    const move = { deed_uid: 'D-1', group_id: 'worker', slot_index: 0, action: 'replace', asset_ref: 'C-2', evict_asset_ref: 'C-1' };
    await a.put('m:D-1|worker|0', move); await b.readChanges();
    const first = await a.askRight('alice', { ids: [], stays: ['m:D-1|worker|0'] }, operations('A1b2C3d4E5'), 'signs');
    assert.equal(await a.maySend('alice', first, TX, Date.now() / 1000 + 600), 'ok');
    assert.match((await refusal(b.askRight('alice', { ids: ['m:D-1|worker|0'] }, operations('F6g7H8i9J0'), 'signs'))).message, /Being signed on another device/);
    const second = await a.askRight('alice', { ids: ['m:D-1|worker|0'] }, operations('F6g7H8i9J0'), 'signs');
    await refusal(a.askRight('alice', { ids: ['m:D-1|worker|0'] }, operations('K1l2M3n4O5'), 'signs'));      // never a third
    await a.endRight(first, 'placed', TX); await b.readChanges();
    assert.equal(b.list('m').length, 1); assert.equal(b.signingOf('m:D-1|worker|0').mine, false);
    assert.equal(await a.maySend('alice', second, 'cd'.repeat(20), Date.now() / 1000 + 600), 'ok');
    await a.endRight(second, 'placed', 'cd'.repeat(20)); await b.readChanges();
    assert.deepEqual(b.list('m'), []);
  },
  async unclear() {   // what a page cannot know does not free a change
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5)); await a.put('o:2', order(6)); await b.readChanges();
    const phone = await a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'sends');
    await a.endRight(phone, 'left'); await b.readChanges();
    assert.equal(b.signingOf('o:1').state, 'paused'); assert.match(a.heldText('o:1'), /phone may still approve/);
    await refusal(a.askRight('alice', { ids: ['o:1'] }, operations('F6g7H8i9J0'), 'sends'));
    await a.endRight(phone, 'placed', TX); await b.readChanges(); assert.deepEqual(b.list('o').map(item => item.key), ['2']);
    // The other tab's refresh said "cancelled" just after this one was allowed to leave: Hive decides, not the page.
    const sent = await a.askRight('alice', { ids: ['o:2'] }, operations('K1l2M3n4O5'), 'signs');
    await a.maySend('alice', sent, TX, Date.now() / 1000 + 600); await a.endRight(sent, 'not_sent'); await b.readChanges();
    assert.equal(b.signingOf('o:2').state, 'sending'); assert.match(a.heldText('o:2'), /checking the result/);
    await refusal(b.askRight('alice', { ids: ['o:2'] }, operations('P1q2R3s4T5'), 'signs'));
  },
  async refresh() {   // the page is gone while its wallet request was open: after a refresh the change is free at once, but a sent one is not
    const a = await device('a'), b = await device('b');
    await a.put('o:1', order(5)); await a.put('o:2', order(6));
    const closed = await a.askRight('alice', { ids: ['o:1'] }, operations('A1b2C3d4E5'), 'signs');
    const sent = await a.askRight('alice', { ids: ['o:2'] }, operations('F6g7H8i9J0'), 'signs');
    await a.maySend('alice', sent, TX, Date.now() / 1000 + 600);
    const pages = JSON.parse(memory.get('ceres:signing-pages:v1'));
    memory.set('ceres:signing-pages:v1', JSON.stringify([...pages, { id: 'a-page-that-still-lives', account: 'alice' }]));
    b.startChanges(); globalThis.dispatchEvent(new Event('ceres:login-changed'));
    await new Promise(r => setTimeout(r, 700)); await b.readChanges();
    assert.equal(b.signingOf('o:1').mine, false, 'a living page keeps its right');
    const answer = await realFetch(`${base}/api/me/signing`, { method: 'POST', headers: { Authorization: `Bearer ${token}`, Origin: base, 'Content-Type': 'application/json', 'X-Ceres-Request': '1' }, body: JSON.stringify({ action: 'gone', page: closed.page }) });
    assert.equal(answer.status, 200); await b.readChanges();
    assert.equal(b.signingOf('o:1'), null); assert.equal(b.signingOf('o:2').state, 'sending');
  },
};
await scenarios[scenario]();
process.exit(0);
