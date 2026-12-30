"""Wallet window (maintainer, 2026-12-26): move a resource between your own regions, and add to a pool from one resource in two approvals."""
from decimal import Decimal
from pathlib import Path

import pytest

from ceres import wallet_lp_operations as operations
from ceres.harvest_routing import Pool, RoutingError, liquidity_funding_split
from tests.ceres.vm_context import read_entry_source, run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"
HERE, THERE = "PR-BRL-41", "PR-CEF-65"


def test_a_move_between_own_regions_names_no_player():
    payload = operations.move("player0007", HERE, THERE, "WOOD", "100", "2", "90", "2.5")["payload"]
    assert "to_player" not in payload
    assert (payload["from_region_uid"], payload["to_region_uid"]) == (HERE, THERE)
    assert payload["from_symbol"] == payload["to_symbol"] == "WOOD"
    operations.validate_payload(payload)
    with pytest.raises(RoutingError):
        operations.move("player0007", HERE, HERE, "WOOD", "100", "2", "90", "2.5")


def test_the_split_uses_everything_and_the_sale_pays_for_the_rest():
    pool = Pool(1, "WOOD", Decimal("1448000000"), Decimal("25960000"), Decimal("60000000"))
    view = liquidity_funding_split(pool, "678279.878", "0.5")
    sold, rest = Decimal(view["swap_resource"]), Decimal(view["deposit_resource"])
    assert sold + rest == Decimal("678279.878")
    need, got = Decimal(view["required_dec"]), Decimal(view["estimated_dec"])
    assert need <= got < need * Decimal("1.02")   # hardly any DEC is left over


CARD = """
const wallet = dec => ({ account: { DEC: dec, SPS: 5, VOUCHER: 0 },
  swap: { symbols: ['WOOD', 'SPS'], directions: ['swap_sell', 'swap_buy'], slippage: '2.5', signing_enabled: true, rates: {} },
  pool: { symbols: ['WOOD', 'SPS'], account_symbols: ['SPS'], external: ['SPS'], reserves: { WOOD: { resource: '1000000', dec: '20000', shares: '1000' }, SPS: { resource: '1000', dec: '1000', shares: '10' } }, positions: {} },
  regions: [{ region_uid: 'PR-BRL-41', plots_owned: 1, balances: { WOOD: 5000 } }, { region_uid: 'PR-CEF-65', plots_owned: 1, balances: { WOOD: 90000 } }] });
const st = swapState('player0007', 'WOOD');
lpSelectView('WOOD', 'player0007', 'pool');
"""


def test_the_second_step_adds_no_more_than_the_dec_received_and_stays_in_the_region_sold_from():
    run_in_module_context(CARD + """
let html = positionHtml('WOOD', wallet(0), 'player0007');
if (!html.includes('lp:pool-way:half')) throw new Error('no choice to sell half: ' + html);
if (positionHtml('SPS', wallet(0), 'player0007').includes('lp:pool-way:half')) throw new Error('SPS settles outside the game: no two-step add');
st.plan = { region: 'PR-BRL-41', sold: 5100, rest: '4900', dec: 90, tx_id: 'a'.repeat(40) };
html = positionHtml('WOOD', wallet(500), 'player0007');      // 90 DEC pairs with 4,500 Wood, not with the 4,900 kept back
if (!html.includes('<b>4,500</b>') || !html.includes('<b>90</b>') || !html.includes('Nothing is in the pool yet') || html.includes('Region 65')) throw new Error('second step: ' + html);
if (!html.includes('lp:pool-stop') || html.includes('lp:pool-remove')) throw new Error('only add or stop: ' + html);
if (!/data-dec="lp:pool-sign"[^>]*disabled/.test(positionHtml('WOOD', wallet(0), 'player0007'))) throw new Error('without DEC nothing can be signed');
const rows = lpRegions('WOOD', wallet(500), 'player0007', 'pool').rows;
if (rows.length !== 1 || rows[0].region_uid !== 'PR-BRL-41') throw new Error('another region could be picked');
""", entry=STATIC / "wallet-lp.js")



def test_the_pool_position_stands_in_the_top_box_and_add_withdraw_are_tabs():
    """Owner 2026-12-27: the position moves out of the Pool form; Add / Withdraw are tabs, where the DEC comes from is a choice."""
    run_in_module_context(CARD + """
const w = wallet(500);
w.pool.positions = { WOOD: { shares: '2.5', share_percent: '0.004', resource_amount: '484.89', dec_amount: '139.95' } };
const box = poolShareHtml('WOOD', w), form = positionHtml('WOOD', w, 'player0007');
for (const part of ['<dt>In the pool, all regions</dt>', '484.89', '139.95']) if (!box.includes(part)) throw new Error(part + ' missing: ' + box);
for (const part of ['%', 'shares', 'Whole pool']) if (box.includes(part)) throw new Error('more than one label and figure: ' + box);
if (form.includes('484.89') || form.includes('share of the pool')) throw new Error('the position is still below the Pool tab: ' + form);
if (!/role="tab" aria-selected="true"[^>]*>Add</.test(form) || !/role="tab" aria-selected="false"[^>]*>Withdraw</.test(form)) throw new Error('no tabs: ' + form);
if (!/<input type="radio"[^>]*pool-way:dec" checked>Use my DEC/.test(form)) throw new Error('no choice: ' + form);
w.pool.account_symbols = ['WOOD'];
if (!poolShareHtml('WOOD', w).includes('<dt>In the pool</dt>')) throw new Error('a balance without regions names regions');
w.pool.account_symbols = [];
w.pool.positions = {};
if (!poolShareHtml('WOOD', w).includes('<dd>0</dd>')) throw new Error('an empty position is 0');
if (poolShareHtml('RESEARCH', w) !== '') throw new Error('a resource without a pool shows one');
""", entry=STATIC / "wallet-lp.js")

STEPS = CARD + """
__setConfirmerClock(Object.fromEntries([['sleep', async () => undefined]]));
__atlas.account = 'player0007';
const ID = 'player0007:WOOD', saved = () => [...__atlas.changes.values()].find(item => item.id.startsWith('p:WOOD|'))?.data || null, T1 = 'a'.repeat(40), T2 = 'b'.repeat(40);
let dec = 98, verdict = { status: 'confirmed', game_result: { dec_amount: '98', resource_amount: '4900' } };
const posts = [];
globalThis.fetch = async (url, options) => {
  const path = url.split('?')[0], body = JSON.parse(options?.body || '{}');
  if (path.startsWith('/api/wallet/lp/')) posts.push([path.slice(15), body]);
  const n = 'ab12cd34ef56ab12';
  const reply = path.endsWith('/preview') ? { nonce: n, payload: { op: 'x', n }, operations: [['custom_json', { id: 'sm_land_operation', json: JSON.stringify({ n }), required_auths: [], required_posting_auths: ['player0007'] }]],
      quote: { input: body.resource_amount, output: '98' }, deposit: { resource_amount: body.resource_amount, dec_amount: body.seen_dec } }
    : path.endsWith('/verify') ? verdict : {};
  return { ok: true, status: 200, json: async () => reply };
};
const ctx = { player: 'player0007', account: () => 'player0007', drawer: () => null, wallet: () => wallet(dec), render: () => {}, reload: async () => {}, setSigning: () => {} };
const target = { closest: () => ({ dataset: { lpSymbol: 'WOOD' } }) };
const press = name => swapAction(ctx, name, target);
const until = async (test, what) => { for (let i = 0; i < 500; i++) { if (test()) return; await new Promise(r => setTimeout(r, 2)); } throw new Error('never: ' + what); };
const tab = () => { states.delete(ID); const fresh = swapState('player0007', 'WOOD'); lpSelectView('WOOD', 'player0007', 'pool'); return fresh; };
const show = one => states.set(ID, one);
const half = one => Object.assign(one.pool, { mode: 'add', half: true, region: 'PR-BRL-41', amount: '5000', splitFor: '5000', split: { sell: '100', dec: '98', rest: '4900', rest_dec: '98' } });
const plan = (extra = {}) => { const data = { region: 'PR-BRL-41', sold: 100, rest: '4900', dec: 98, tx_id: T1, ...extra }; __atlas.put('p:WOOD|' + data.tx_id, data); };
const run = work => work().then(() => process.exit(0), error => { console.error(error); process.exit(1); });
"""


def _steps(body, gate="return { txId: context.__tx };"):
    source = read_entry_source(STATIC / "wallet-lp.js")
    for old, new in (("requestBroadcastThroughGate(ctx.player", "__stubGate(ctx.player"), ("walletReady(ctx.player)", "true"), ("walletReady(player)", "true")):
        assert old in source
        source = source.replace(old, new)
    run_in_module_context(STEPS + "run(async () => {" + body + "});", entry=STATIC / "wallet-lp.js", source=source,
                          extra_context_js="context.__asked = 0; context.__tx = 'a'.repeat(40);\ncontext.__metas = []; context.__stubGate = async (_a, _o, _r, _k, ...rest) => { context.__asked += 1; " + gate + " };\n")


def test_both_steps_run_once_and_the_plan_survives_a_reload_between_them():
    _steps("""
      let one = tab(); half(one);
      await press('pool-sign'); await until(() => saved(), 'the plan after step 1');
      const kept = saved();
      if (kept.tx_id !== T1 || kept.rest !== '4900' || kept.dec !== 98 || kept.region !== 'PR-BRL-41') throw new Error(JSON.stringify(kept));
      await until(() => one.stage === 'edit' && !one.checking, 'step 1 closed');
      one = tab();                                              // reload
      if (one.plan?.tx_id !== T1) throw new Error('plan lost on reload');
      context_tx(T2);
      await press('pool-sign'); await until(() => one.stage === 'done', 'step 2 done');
      const add = posts.filter(([path, body]) => path === 'preview' && body.kind === 'add');
      if (add.length !== 1 || add[0][1].resource_amount !== '4900' || add[0][1].seen_dec !== '98') throw new Error(JSON.stringify(add));
      if (saved() || one.plan || __asked !== 2) throw new Error('plan kept or asked ' + __asked);
    """.replace("context_tx(T2);", "globalThis.__tx = T2;"))


def test_a_second_tab_cannot_add_again_after_the_first_finished_or_stopped():
    _steps("""
      plan(); const b = tab(); const a = tab();                 // both tabs hold the plan
      await press('pool-sign'); await until(() => a.stage === 'done', 'tab A done');
      show(b); if (!b.plan) throw new Error('setup: tab B still shows the old plan');
      const before = posts.length;
      await press('pool-sign');
      if (__asked !== 1 || posts.length !== before) throw new Error('tab B asked again');
      if (b.plan || !b.lpNote.includes('already finished or stopped')) throw new Error('tab B: ' + b.lpNote);
      startPlan('player0007', 'WOOD', b, { region: 'PR-BRL-41', sold: 100, rest: '4900', dec: 98, tx_id: T1 });   // a slow tab confirms the same sale late
      if (saved() || b.plan) throw new Error('a finished step came back');
      plan({ tx_id: T2 }); const d = tab(); const c = tab();
      await press('pool-stop'); if (saved()) throw new Error('stop keeps the plan');
      show(d); await press('pool-sign');
      if (__asked !== 1) throw new Error('stopped in one tab, signed in the other');
    """)


def test_a_finished_step_never_comes_back_and_a_step_that_was_not_saved_says_so():
    _steps("""
      plan(); const one = tab(); await press('pool-sign'); await until(() => one.stage === 'done', 'step 2 done');
      await until(() => !saved(), 'taken off the production server');
      if (one.plan) throw new Error('a finished step is still offered');
    """)
    _steps("""
      const one = tab(); half(one); __atlas.down = true; SAVE_LIMIT_MS_FOR_TEST = 1;
      await press('pool-sign'); await until(() => one.lpNote, 'a note');
      if (!one.lpNote.includes('could not be saved') || !one.lpNote.includes('Add it when the production server can be reached again')) throw new Error(one.lpNote);
      await until(() => one.stage !== 'confirming', 'step 1 closed');
      if (!lpNoteHtml('WOOD', 'player0007', 'pool').includes('Use my DEC')) throw new Error('the note is not shown');
      if (one.plan?.tx_id !== T1) throw new Error('this page forgot the second step');
    """.replace("SAVE_LIMIT_MS_FOR_TEST = 1;", ""))


def test_a_second_step_that_waits_to_be_saved_is_never_signed_without_its_right():
    """Review 29 Dec 2026: another device could deposit it a second time as soon as the waiting plan reached the production server."""
    _steps("""
      for (const how of ['waits', 'away', 'saved nowhere']) {
        states.delete(ID); plansHere.set('player0007:WOOD', { region: 'PR-BRL-41', sold: 100, rest: '4900', dec: 98, tx_id: T1 }); __metas.length = 0;
        const one = tab(); one.stage = 'edit';
        kept.clear(); if (how === 'waits') kept.set('player0007', { flight: [], queue: [] }); stagingBlocked = () => (how === 'away' ? 'away' : '');
        await press('pool-sign'); await until(() => __metas.length, 'asked: ' + how);
        if (Boolean(__metas[0].staged) !== (how !== 'saved nowhere')) throw new Error(how + ': ' + JSON.stringify(__metas[0]));
        localStorage.clear(); donePlansHere.clear();
      }
    """, gate="context.__metas.push(rest[0] || {}); throw Object.assign(new Error('declined'), { broadcasted: false });")


def test_no_new_sale_starts_while_a_second_step_waits():
    _steps("""
      const c = tab(); half(c); plan();                         // the plan appeared after this tab opened the form
      await press('pool-sign');
      if (c.plan?.tx_id !== T1 || posts.some(([, body]) => body.kind && body.kind !== 'add')) throw new Error('sale started: ' + JSON.stringify(posts));
      const add = posts.find(([path, body]) => path === 'preview' && body.kind === 'add');
      if (add && add[1].resource_amount !== '4900') throw new Error('not the waiting second step');
    """)


def test_a_deposit_with_an_unknown_end_is_not_offered_again():
    """Review 2026-12-27: after 70 minutes without an answer the card said "Nothing is in the pool yet" and offered a second deposit."""
    _steps("""
      plan(); const one = tab(); verdict = { status: 'not_found' };
      Object.assign(one, { stage: 'confirming', receipt: { kind: 'add', symbol: 'WOOD', region: 'PR-BRL-41', resource: 4900, dec: 98, plan: T1, nonce: 'ab12cd34ef56ab12', tx_id: T2, payload: {}, signed_at: new Date(Date.now() - 71 * 60000).toISOString() } });
      resumeSwapChecks(ctx); await until(() => one.stage === 'edit', 'given up');
      if (one.plan || saved()) throw new Error('the second approval is still offered');
      if (!one.lpNote.includes('could not find out') || !one.lpNote.includes('pool position')) throw new Error(one.lpNote);
    """)


def test_a_balance_without_the_new_dec_offers_no_smaller_second_step():
    _steps("""
      plan(); const one = tab(); dec = 10;
      const html = positionHtml('WOOD', wallet(dec), 'player0007');
      if (!html.includes('<b>4,900</b>') || !html.includes('Waiting for your DEC') || !/data-dec="lp:pool-sign"[^>]*disabled/.test(html)) throw new Error(html);
      await press('pool-sign'); if (__asked || posts.length) throw new Error('signed on an old balance');
    """)


def test_a_refused_or_declined_second_step_stays_and_an_unknown_one_is_not_offered():
    _steps("""
      plan(); const one = tab(); verdict = { status: 'failed', message: 'Not enough DEC' };
      await press('pool-sign'); await until(() => one.stage === 'refused', 'refused');
      if (!saved()) throw new Error('a refused step was dropped');
      await press('done'); if (one.stage !== 'edit' || !one.plan) throw new Error('not offered again after a refusal');
    """)
    _steps("""
      plan(); const one = tab(); await press('pool-sign');
      if (one.stage !== 'edit' || !one.plan || !one.lpNote.includes('Nothing was sent')) throw new Error(one.stage + one.lpNote);
    """, gate="const e = new Error('Request was canceled by the user'); e.broadcasted = false; throw e;")
    _steps("""
      plan(); const one = tab(); verdict = { status: 'not_found' }; await press('pool-sign');
      if (one.stage !== 'confirming' || !one.receipt.unknownOutcome) throw new Error('unknown: ' + one.stage);
      await press('pool-sign'); if (__asked !== 1) throw new Error('asked twice on an unknown outcome');
      const again = tab(); if (again.stage !== 'confirming') throw new Error('reload lost the open request: ' + again.stage);
    """, gate="throw new Error('timeout');")


@pytest.fixture
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from ceres import routes_wallet_lp
    from ceres.app import create_app
    from ceres.config import CeresConfig
    monkeypatch.setattr(routes_wallet_lp, "_pools", lambda: {"WOOD": Pool(1, "WOOD", Decimal("1448000000"), Decimal("25960000"), Decimal("60000000")),
                                                             "SPS": Pool(2, "SPS", Decimal("1000000"), Decimal("1000000"), Decimal("1000"), True)})
    with TestClient(create_app(CeresConfig(root=tmp_path, player="player0007", card_art_cache_enabled=False))) as test_client:
        yield test_client


def test_the_split_route_prices_one_resource_and_refuses_sps_and_bad_amounts(client):
    ask = lambda symbol, amount: client.post("/api/wallet/lp/split?player=player0007", json={"resource_symbol": symbol, "amount": amount})
    good = ask("WOOD", "1000").json()
    assert Decimal(good["sell"]) + Decimal(good["rest"]) == 1000 and "operations" not in good
    assert [ask(*pair).status_code for pair in (("SPS", "10"), ("RESEARCH", "10"), ("WOOD", "0"), ("WOOD", "-1"), ("WOOD", "x"), ("WOOD", None))] == [422] * 6
