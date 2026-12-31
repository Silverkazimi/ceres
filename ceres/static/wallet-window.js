// The wallet: every balance in a list, the chosen one with its regions and what you can do with it. Computer screens show both
// side by side, phones one after the other (`step`: 'list' or 'detail').
// It only draws. regional-dec.js owns the state and the DEC change, wallet-claim.js the SPS claim, wallet-lp.js swap, send and pool.
import { esc, regionLabel } from './format.js';
import { tokenIcon, tokenLabel } from './harvest-state.js';
import { WALLET_TABS, plaque, rewardsHtml } from './wallet-resources.js';
import { requestTimeout, REQUEST_TIMED_OUT } from './shared-confirmer.js';
import { checkClockHtml, walletAsk, walletClockHtml, walletControlsHtml, walletReady, walletSignLabelHtml } from './wallet.js';
import { claimHtml } from './wallet-claim.js';
import { approvalsHtml, lpActivity, lpNoteHtml, lpPlan, lpRegions, lpSelectView, poolShareHtml, positionHtml, swapHtml } from './wallet-lp.js';
import { outcomeHtml } from './step-screen.js';
import { resourceGroup, resourceSymbolsWhere } from './resources.js';

const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const BACK_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg>';
const REFRESH_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/></svg>';
const ACCOUNT_ROWS = ['DEC', 'SPS', 'VOUCHER'];
const BASIC = ['GRAIN', 'WOOD', 'STONE', 'RESEARCH', 'AURA', 'TRIFOIL'];   // Iron is an ore (maintainer, 26 Dec 2026)
const GROUPS = [['basic', 'Basic'], ['magical', 'Magical'], ['food', 'Food'], ['ores', 'Ores'], ['stones', 'Stones'], ['bars', 'Bars, planks']];
const usedGroups = () => GROUPS.filter(([key]) => WALLET_TABS.some(symbol => !ACCOUNT_ROWS.includes(symbol) && groupOf(symbol) === key));
export const isGroup = key => usedGroups().some(([used]) => used === key);
const GROUP_OF = { Ores: 'ores', 'Metal Bars': 'bars', Planks: 'bars', 'Elemental Foods': 'food', 'Elemental Stones': 'stones', Magical: 'magical' };
const SENDABLE = resourceSymbolsWhere('transferable');
const CARDS = 3;            // region cards in one row; more regions than this open as a list
const SEARCH_FROM = 10;     // a list this long gets a search field

// A balance the game added before Ceres knows its kind is listed with the basic ones, never left out.
export const groupOf = symbol => symbol === 'VOUCHER' ? 'basic' : GROUP_OF[BASIC.includes(symbol) ? '' : resourceGroup(symbol)] || 'basic';
const name = symbol => symbol === 'VOUCHER' ? 'Vouchers' : ['DEC', 'SPS'].includes(symbol) ? symbol : tokenLabel(symbol);
const icon = symbol => tokenIcon(symbol) ? `<img src="${esc(tokenIcon(symbol))}" alt="">` : '';
// Whole numbers are enough to read a balance; a small one keeps its decimals. Never rounded up above what is there.
export function short(value) {
  if (value == null || !Number.isFinite(Number(value))) return '—';
  const number = Number(value);
  return Math.abs(number) >= 100 ? Math.floor(number).toLocaleString('en-US') : number.toLocaleString('en-US', { maximumFractionDigits: 3 });
}
const exact = value => Number(value).toLocaleString('en-US', { maximumFractionDigits: 3 });
const btn = (action, label, { kind = 'secondary', disabled = false, extra = '' } = {}) =>
  `<button type="button" class="ceres-btn ceres-btn--${kind}" data-control-density="comfortable" data-dec="${action}"${extra}${disabled ? ' disabled' : ''}>${label}</button>`;

export function totalOf(symbol, wallet) {
  const held = (wallet?.regions || []).filter(row => row.balances?.[symbol] != null);
  if (ACCOUNT_ROWS.includes(symbol)) return wallet?.account?.[symbol] ?? null;
  return held.length ? held.reduce((sum, row) => sum + Number(row.balances[symbol]), 0) : wallet?.account?.[symbol] ?? null;
}

// The resources of a group: highest amount first. One not read yet stands above the empty ones.
export function largestFirst(symbols, wallet) {
  const amount = symbol => { const total = totalOf(symbol, wallet); return total == null ? Number.MIN_VALUE : Number(total) || 0; };
  return symbols.slice().sort((a, b) => amount(b) - amount(a));
}

const stakeRows = D => (D.data?.regions || []).slice().sort((a, b) => Number(b.shortfall || 0) - Number(a.shortfall || 0) || Number(b.staked || 0) - Number(a.staked || 0)
  || String(a.region_uid).localeCompare(String(b.region_uid), undefined, { numeric: true }));
export function defaultStakeRegion(D) { return stakeRows(D).find(row => !row.error)?.region_uid || null; }

function accountNote(symbol, D) {
  if (symbol === 'DEC') {
    const staked = D.wallet?.staked_dec?.overall, missing = stakeRows(D).filter(row => Number(row.shortfall) > 0);
    return `${staked != null ? `<small>${short(staked)} staked</small>` : ''}${missing.length === 1 ? `<small class="is-warn">${short(missing[0].shortfall)} short</small>` : missing.length ? `<small class="is-warn">Short in ${missing.length} regions</small>` : ''}`;
  }
  if (symbol === 'SPS') {
    const waiting = D.rewards?.next_claim_at && Date.parse(D.rewards.next_claim_at) > Date.now();
    const staked = D.wallet?.account?.SPSP;
    return `${staked != null ? `<small>${short(staked)} staked</small>` : ''}${Number(D.rewards?.total) > 0 && !waiting ? `<small class="is-ok">${short(D.rewards.total)} to claim</small>` : ''}`;
  }
  return '';
}
function listHtml(D, group, open) {
  const row = (symbol, look = 'ww-row') => `<button type="button" class="ceres-btn ceres-btn--choice ${look}" data-control-density="comfortable" data-dec="tab:${esc(symbol)}" aria-pressed="${symbol === D.tab}"${open(symbol) ? '' : ' disabled'}>${icon(symbol)}<span><strong>${esc(name(symbol))}</strong>${accountNote(symbol, D)}${lpPlan(symbol, D.player) ? '<small class="is-warn">Pool: 1 approval left</small>' : ''}</span><b>${D.wallet ? short(totalOf(symbol, D.wallet)) : '—'}</b></button>`;
  const used = usedGroups();
  const tabs = used.length < 2 ? '' : `<div class="ww-groups" role="group" aria-label="Kind of resource">${used.map(([key, label]) => btn(`group:${key}`, label, { extra: ` aria-pressed="${key === group}"` })).join('')}</div>`;
  return `<nav class="ww-list" aria-label="Balances"><div class="ww-money">${['DEC', 'SPS'].map(symbol => row(symbol, 'ww-coin ww-coin-main')).join('')}</div>${tabs}<div class="ww-rows">${largestFirst(WALLET_TABS.filter(symbol => !['DEC', 'SPS'].includes(symbol) && groupOf(symbol) === group), D.wallet).map(symbol => row(symbol)).join('')}</div></nav>`;
}

// rows: [{ uid, name, amount (html) }]. Up to three regions are cards; with more, the biggest two (always the chosen one) and a
// button to the whole list, which takes the place of the form until a region is picked.
function regionCard(row, chosen, locked, listed = false) {
  const inside = `<span class="ww-region-name">${plaque(row.uid)}${listed ? `<small>${esc(row.name)}</small>` : ''}</span>${listed ? `<span class="ww-region-sum">${row.amount}</span>` : row.amount}`;
  const search = listed ? ` data-search="${esc(`${regionLabel(row.uid)} ${row.name}`.toLowerCase())}"` : '';
  return chosen === undefined ? `<div class="ww-region"${search}>${inside}</div>`
    : `<button type="button" class="ceres-btn ceres-btn--choice ww-region" data-control-density="comfortable" data-dec="region:${esc(row.uid)}" aria-pressed="${row.uid === chosen}"${search}${locked ? ' disabled' : ''}>${inside}</button>`;
}
export function regionCards(rows, chosen) {
  if (rows.length <= CARDS) return rows;
  const first = rows.slice(0, CARDS - 1);
  const picked = rows.find(row => row.uid === chosen);
  return !picked || first.includes(picked) ? first : [first[0], picked];
}
function regionsHtml({ title, rows, chosen, locked, listOpen, query, extra = '', hint = '' }) {
  if (!rows.length) return '';
  const readOnly = chosen === undefined;
  const search = rows.length >= SEARCH_FROM ? `<input type="search" class="ceres-wide-input ww-search" data-control-density="comfortable" data-region-search placeholder="Region number or name" aria-label="Search your regions" autocomplete="off" spellcheck="false" value="${esc(query)}">` : '';
  const head = (label, more = '') => `<div class="ww-regions-head"><h4>${label}</h4>${more}</div>`;
  if ((listOpen && !locked && rows.length > CARDS) || (readOnly && rows.length > CARDS)) {
    return `<section class="ww-regions is-list">${head(readOnly ? title : 'Choose a region', `${search}${readOnly ? '' : btn('regions:close', 'Back')}`)}<div class="ww-region-grid ww-region-all">${rows.map(row => regionCard(row, chosen, locked, true)).join('')}</div><p class="ww-none" hidden>No region matches.</p></section>`;
  }
  const more = rows.length > CARDS ? `<button type="button" class="ceres-btn ceres-btn--choice ww-region ww-region-more" data-control-density="comfortable" data-dec="regions:open"${locked ? ' disabled' : ''}><strong>All ${rows.length} regions</strong>${hint}</button>` : rows.length < CARDS ? extra : '';
  return `<section class="ww-regions">${head(title)}<div class="ww-region-grid">${regionCards(rows, chosen).map(row => regionCard(row, chosen, locked)).join('')}${more}</div></section>`;
}
const amountHtml = (value, symbol) => `<b>${icon(symbol)}${short(value)}</b>`;
// In the Pool view every region also shows its part of the pool position. The game keeps one position for all regions; Ceres divides it by
// where the deposits came from (/api/wallet/pool-regions), so a part is about right (≈). Only a history read back to an empty position
// (`whole`) proves that one region has it all or that another has nothing.
export function regionPoolAmount(symbol, wallet, uid) {
  const position = wallet?.pool?.positions?.[symbol];
  if (!(Number(position?.shares) > 0)) return null;
  const shares = wallet.poolRegions?.shares?.[symbol];
  if (!shares) return { text: wallet.poolRegionsBusy ? '…' : '—', part: 0 };
  const part = Number(shares[uid] || 0), value = part * Number(position.resource_amount);
  return { text: `${(part > 0 && part < 1) || !wallet.poolRegions.whole?.includes(symbol) ? '≈ ' : ''}${short(value >= 1000 ? Math.round(value) : value)}`, part };
}
const withPool = (row, symbol, wallet) => {
  const pool = regionPoolAmount(symbol, wallet, row.uid);
  return pool ? { ...row, pool: pool.part, amount: `${row.amount}<small class="ww-region-pool">Pool <span>${pool.text}</span></small>` } : row;
};
const balanceRow = (row, symbol) => ({ uid: row.region_uid, name: String(row.name || '').replace(/^\d+\s*-\s*/, ''), amount: amountHtml(row.balances[symbol], symbol) });

const viewTabs = (views, view, locked) => `<div class="ww-views" role="group" aria-label="What to do">${views.map(([key, label]) => btn(`view:${key}`, label, { disabled: locked, extra: ` aria-pressed="${key === view}"` })).join('')}</div>`;
export function viewsOf(symbol, wallet) {
  if (symbol === 'DEC') return [['stake', 'Stake'], ['unstake', 'Unstake']];
  const swap = wallet?.swap?.symbols?.includes(symbol), pool = wallet?.pool?.symbols?.includes(symbol);
  return [...(symbol === 'SPS' ? [['claim', 'Claim']] : []), ...(swap ? [['swap', 'Swap']] : []), ...(swap && !ACCOUNT_ROWS.includes(symbol) ? [['send', 'Send']] : []), ...(pool ? [['pool', 'Pool']] : [])];
}

// Signing and result, in the box every Ceres transaction uses. `st` is wallet-lp.js' own state of this token.
const unit = (value, symbol, approx = false) => `<span class="os-name">${value == null ? '—' : `${approx ? '≈ ' : ''}${exact(value)}`} ${esc(name(symbol))}${icon(symbol)}</span>`;
// What a signing is about, in one row: [label, amount, symbol, approximate, region] with a large icon, an arrow or a plus between two of
// them, then short facts such as the region of a swap. Long amounts show whole numbers. The same resource twice shows its icon once.
const figure = ([label, value, symbol, approx, region], index, all) => `<div class="ww-deal-figure${index && all[0][2] === symbol ? ' is-same' : ''}">${icon(symbol)}<div><span>${label}</span><b>${value == null ? '—' : `${approx ? '≈ ' : ''}${Number(value) >= 100000 ? short(value) : exact(value)}`} <small>${esc(name(symbol))}</small></b></div>${region ? plaque(region) : ''}</div>`;
const dealHtml = (figures, between, facts) => `<div class="ww-deal">${figures.map(figure).join(`<span class="ww-deal-between" aria-hidden="true">${between}</span>`)}${facts.length ? `<div class="ww-deal-facts">${facts.map(([label, value]) => `<div><span>${label}</span><b>${value}</b></div>`).join('')}</div>` : ''}</div>`;
const timedOutBox = timeout => ({ title: 'The request timed out', text: REQUEST_TIMED_OUT.replace('The request timed out on your phone. ', ''), tone: 'warn', step: 1, clock: checkClockHtml(timeout.until) });
const openTimeout = (player, ops) => Array.isArray(ops) ? requestTimeout(player, ops) : null;
const TIMED_OUT = { title: 'Timed out, nothing was sent', tone: 'bad', step: 1 };
export function lpOutcome(symbol, st, player) {
  const r = st.receipt, done = st.stage === 'done';
  const pool = ['add', 'remove'].includes(r.kind), send = r.kind === 'transfer';
  const own = send && String(r.to_player).toLowerCase() === String(player).toLowerCase();
  const what = own ? 'the move' : send ? 'sending' : r.kind === 'add' ? 'adding to the pool' : r.kind === 'remove' ? 'the withdrawal' : 'the swap';
  const token = r.kind === 'add' ? r.symbol : r.pay;    // what a second approval sends to the pool
  const figures = [], facts = [];
  if (pool) {
    if (r.pct) facts.push(['Your share', `${esc(String(r.pct))}%`]);
    if (r.resource != null || r.dec != null) figures.push([r.kind === 'add' ? 'You add' : 'You receive', r.resource, r.symbol, !r.reported], ['and', r.dec, 'DEC', !r.reported]);
  } else if (send) {
    if (r.input != null) figures.push([own ? 'You move' : 'You send', r.input, symbol, false, r.region]);
    if (r.output != null || r.estimate != null) figures.push([own ? done ? 'Arrived' : 'Arrives' : `@${esc(r.to_player)} ${done ? 'received' : 'receives'}`, done ? r.output : r.estimate, symbol, !done, r.to_region]);
  } else if (r.input != null) figures.push([done ? 'You paid' : 'You pay', r.input, r.pay], [done ? 'You received' : 'You receive', st.stage === 'settling' ? null : r.output, r.receive, !done && st.stage !== 'settling']);
  if (r.region && !send) facts.push([['swap_buy', 'remove', 'add'].includes(r.kind) ? 'Into' : 'From', plaque(r.region)]);
  if (send && !own && figures.length < 2) facts.push(['To', `@${esc(r.to_player)}`]);
  const picture = `${figures.length || facts.length ? dealHtml(figures, pool ? '+' : '→', facts) : ''}`;
  const links = r.funding_tx ? `<a href="https://hivehub.dev/tx/${encodeURIComponent(r.funding_tx)}" target="_blank" rel="noopener noreferrer">View the ${esc(name(token))} transfer</a>` : '';
  const act = (action, label, kind = 'primary') => btn(`lp:${action}`, label, { kind, disabled: Boolean(st.busy) });
  let box;
  if (st.stage === 'signing') {
    box = r.asked_at ? { ...walletAsk(what), step: 1, clock: walletClockHtml(Date.parse(r.asked_at)) }
      : { title: 'Checking the price', step: 0 };
  } else if (st.stage === 'confirming') {
    const timeout = r.tx_id ? null : openTimeout(player, r.ops);
    box = timeout ? timedOutBox(timeout) : !r.tx_id ? { title: 'Not confirmed yet', text: `${st.historyUnreadable ? 'Hive could not be read just now.' : 'Your wallet did not say whether it was sent.'} Ceres keeps looking for it. Do not sign it again.`, tone: 'warn', step: 2 }
      : { title: 'Waiting for the game', text: 'You can close the wallet. Ceres keeps checking.', step: 2 };
  } else if (st.stage === 'funding' && !st.busy) {
    const ready = walletReady(player);
    const leave = r.kind === 'swap_sell' ? act('done', 'Stop this sale', 'secondary') : '';   // nothing left the wallet yet
    box = { title: `Now send your ${name(token)}`, text: st.fundError || `The game accepted the ${pool ? 'deposit' : 'swap'} and waits for your ${name(token)}.`, tone: st.fundError ? 'bad' : 'wait', step: 1,
      actions: `<span class="wallet-sign-pair">${ready ? '' : walletControlsHtml(player)}${btn('lp:fund', `Send ${esc(name(token))}`, { kind: 'primary', disabled: !ready })}</span>${leave}` };
  } else if (st.stage === 'funding' || st.stage === 'funding-signing') {
    box = st.stage === 'funding' ? { title: `Preparing your ${name(token)}`, step: 0 } : { ...walletAsk(`sending your ${name(token)}`, 'Active'), step: 1 };
  } else if (st.stage === 'timedout') {
    box = { ...TIMED_OUT, text: 'Send again shows you the current price before you sign.', actions: `${act('done', 'Close', 'secondary')}${act('again', 'Send again')}` };
  } else if (st.stage === 'settling' && r.fundingUnknown && !r.funding_tx && openTimeout(player, r.funding_ops)) {
    box = timedOutBox(openTimeout(player, r.funding_ops));
  } else if (st.stage === 'settling') {
    box = { title: 'Waiting for the pool to pay', text: st.settleNote || 'The game accepted it. Nothing needs to be signed again.', step: 2, actions: r.kind === 'remove' ? act('done', 'Close', 'secondary') : '' };
  } else if (st.stage === 'refused') {
    box = { title: 'The game refused it', text: `${st.refusal || 'The game gave no reason.'} ${send ? 'Nothing left your region.' : 'Nothing was spent.'}`, tone: 'bad', actions: act('done', 'Close') };
  } else {
    const missing = pool ? r.resource == null || r.dec == null : r.output == null;
    box = { title: own ? 'Moved' : send ? 'Sent' : r.kind === 'add' ? 'Added to the pool' : r.kind === 'remove' ? 'Withdrawn from the pool' : 'Swap complete', text: missing ? 'The game did not report every amount. Your balance shows it.' : '', tone: 'good', step: 3, actions: act('done', 'Done') };
  }
  const approvals = r.plan ? approvalsHtml(symbol, pool ? done ? 2 : 1 : 0) : '';
  return `<div class="ww-outcome" data-lp-symbol="${esc(symbol)}" data-lp-stage="${esc(st.stage)}">${approvals}${outcomeHtml({ picture, txId: r.tx_id, ...box, actions: `${links}${box.actions || ''}` })}</div>`;
}

function decOutcome(D, { harvestHtml, sharedNote }) {
  const p = D.pending, failed = p.status === 'failed', confirmed = p.status === 'confirmed', notSent = p.status === 'not_sent';
  const picture = dealHtml([[p.action === 'stake' ? 'You stake' : 'You take back', p.amount, 'DEC']], '', [[p.action === 'stake' ? 'Into' : 'From', plaque(p.region_uid)]]);
  const noHarvest = p.harvest?.state === 'not_triggered';
  const close = btn('done', 'Done', { kind: 'primary', disabled: D.busy });
  const timeout = p.status === 'pending' && !p.tx_id ? openTimeout(D.player, p.ops) : null;
  const box = confirmed ? { title: p.action === 'stake' ? 'DEC staked' : 'DEC unstaked', text: noHarvest ? 'The region was not harvested. Its production is still there.' : '', tone: 'good', step: 3, actions: close }
    : failed ? { title: 'The game refused it', text: p.message || 'The game gave no reason.', tone: 'bad', actions: close }
    : notSent && p.timed_out ? { ...TIMED_OUT, text: 'Send again shows you the current figures before you sign.', actions: `${btn('done', 'Close', { disabled: D.busy })}${btn('again', 'Send again', { kind: 'primary', disabled: D.busy })}` }
    : notSent ? { title: 'Not sent', text: p.message || 'Hive has no record of this change. Nothing changed.', tone: 'bad', actions: close }
    : timeout ? timedOutBox(timeout)
    : D.signing && !p.tx_id ? { ...walletAsk(p.action === 'stake' ? 'staking' : 'unstaking'), step: 1, clock: walletClockHtml(p.asked_at) }
    : p.tx_id ? { title: 'Waiting for the game', text: 'You can close the wallet. Ceres keeps checking.', step: 2 }
    : { title: 'Not confirmed yet', text: sharedNote || 'Ceres keeps looking for it. Do not sign it again.', tone: 'warn', step: 2 };
  return `<div class="ww-outcome">${outcomeHtml({ picture, txId: p.tx_id, ...box })}${confirmed && !noHarvest ? harvestHtml(p.harvest) : ''}</div>`;
}
function decForm(D) {
  const review = D.review, row = review && D.data?.regions?.find(item => item.region_uid === review.region_uid);
  if (!row) return '';
  if (row.error) return `<p class="ww-note is-bad" role="alert">${esc(row.error)}</p>`;
  const stake = review.action === 'stake', preview = review.previewAmount === review.amount ? review.preview : null;
  const max = stake ? D.data.balance : row.staked, fill = stake ? Number(row.shortfall) : Number(row.surplus);
  const after = preview ? preview.after : row.staked, needed = preview ? preview.region.required : row.required;
  const gap = preview ? Number(preview.shortfall_after) || 0 : Number(row.shortfall) || 0;
  const ready = walletReady(D.player), risky = preview?.shortfall_after && !review.shortfallConfirmed;
  const sign = risky ? btn('confirm-shortfall', 'Continue anyway', { disabled: D.busy, extra: ' data-control-case="destructive"' })
    : `<span class="wallet-sign-pair">${ready ? '' : walletControlsHtml(D.player)}${btn('sign', review.previewing ? 'Checking…' : preview ? walletSignLabelHtml(`${stake ? 'Stake' : 'Unstake'} with`, D.player) : 'Enter an amount', { kind: 'primary', disabled: D.busy || !preview || review.previewing || !preview.signing_enabled || !ready })}</span>`;
  return `<div class="ww-form ww-dec"><div class="wallet-swap-box"><div class="ww-line"><span>${stake ? 'You stake' : 'You take back'}</span><span class="ww-shortcuts">${btn('needed', stake ? 'Fill the gap' : 'Only the surplus', { disabled: D.busy || !(fill > 0) || (stake && !(Number(max) > 0)) })}${btn('maximum', 'All', { disabled: D.busy || !(Number(max) > 0) })}</span></div>
      <div class="ww-line"><span class="wallet-swap-name">${icon('DEC')}<strong>DEC</strong></span><input id="dec-amount" type="text" class="ceres-wide-input wallet-swap-amount" data-control-density="compact" inputmode="decimal" autocomplete="off" placeholder="0" aria-label="Amount in DEC" value="${esc(review.amount)}"${D.busy ? ' disabled' : ''}></div>
      <div class="ww-line"><span>${short(max)} ${stake ? 'in your wallet' : 'staked here'}</span></div></div>
    <dl class="wallet-swap-box"><div class="ww-line"><dt>${preview ? 'Staked after this' : 'Staked now'}</dt><dd>${short(after)}</dd></div><div class="ww-line"><dt>Needed by your workers</dt><dd>${short(needed)}</dd></div><div class="ww-line ${gap > 0 ? 'is-warn' : 'is-ok'}"><dt>${gap > 0 ? 'Short' : 'Surplus'}</dt><dd>${short(gap > 0 ? gap : Number(after) - Number(needed))}</dd></div></dl>
    <p class="ww-note">${risky ? `This region will ${stake ? 'still be' : 'be'} ${short(gap)} DEC short, so your workers there produce less.` : 'This can harvest the region at the same time.'}</p>${preview && !preview.signing_enabled ? '<p class="ww-note is-warn">Signing is disabled on this server.</p>' : ''}${preview?.operations ? `<details class="ww-note"><summary>Show Hive operation</summary><pre>${esc(JSON.stringify(preview.operations, null, 2))}</pre></details>` : ''}<div class="ww-actions">${sign}</div></div>`;
}

// Withdrawing starts with the regions that have the most in the pool; adding with those that hold the most. The order is taken once
// when the pool amounts are first known, and stays until another view, tab or list opens, so cards do not keep moving.
let poolOrdered = { key: '', first: [] };
export function forgetPoolOrder() { poolOrdered = { key: '', first: [] }; }
function poolOrder(rows, way, key) {
  if (way !== 'into') { poolOrdered = { key: '', first: [] }; return rows; }
  if (poolOrdered.key !== key && rows.some(row => row.pool > 0)) poolOrdered = { key, first: rows.filter(row => row.pool > 0).sort((a, b) => b.pool - a.pool).map(row => row.uid) };
  if (poolOrdered.key !== key) return rows;
  const place = row => { const at = poolOrdered.first.indexOf(row.uid); return at < 0 ? poolOrdered.first.length : at; };
  return [...rows].sort((a, b) => place(a) - place(b));
}
function claimView(D) {
  const p = D.claim.pending, r = D.claim.review, spsRows = list => (list || []).filter(row => Number(row.balance) > 0).map(row => [esc(row.label), unit(row.balance, 'SPS')]);
  if (p) {
    const done = p.status === 'confirmed', failed = p.status === 'failed', timeout = !done && !failed && !p.tx_id ? openTimeout(D.player, p.ops) : null, late = !done && !failed && p.phase === 'late', asked = D.signing && p.phase !== 'sent';
    const paid = done && p.payout ? [...(p.payout.staked ? [['Added to your staked SPS', unit(p.payout.staked.change, 'SPS')]] : []), ...(p.payout.liquid ? [['Added to your SPS', unit(p.payout.liquid.change, 'SPS')]] : []), ...(Number(p.payout.delegated) > 0 ? [['To SPS delegators', unit(p.payout.delegated, 'SPS')]] : [])] : [];
    const box = done ? { title: 'SPS claimed', tone: 'good', step: 3, actions: btn('claim:done', 'Done', { kind: 'primary' }) }
      : failed && p.timed_out ? { ...TIMED_OUT, text: p.shown === false ? 'Nothing was claimed. You can claim again.' : 'Send again shows you the claim before you sign.', actions: btn('claim:retry', p.shown === false ? 'Back to the claim' : 'Send again', { kind: 'primary' }) }
      : failed ? { title: 'The claim did not work', text: p.message || 'The game refused this claim.', tone: 'bad', actions: btn('claim:retry', p.shown === false ? 'Back to the claim' : 'Review claim again', { kind: 'primary' }) }
      : timeout ? timedOutBox(timeout)
      : late ? { title: 'Not confirmed yet', text: 'Ceres keeps checking this claim.', tone: 'warn', step: 2, actions: btn('claim:retry', p.shown === false ? 'Back to the claim' : 'Review claim again') }
      : asked ? { ...walletAsk('the claim'), step: 1, clock: walletClockHtml(p.asked_at) }
      : { title: 'Waiting for the game', text: 'You can close the wallet. Ceres keeps checking.', step: 2 };
    return `<div class="ww-outcome">${outcomeHtml({ rows: [...(p.total == null ? [] : [['SPS', unit(p.total, 'SPS')]]), ...paid], txId: p.tx_id, ...box })}</div>`;
  }
  if (r) {
    const ready = walletReady(D.player), off = D.claim.busy || D.busy;
    return `<div class="ww-outcome">${outcomeHtml({ title: 'Check the claim', step: 0, rows: [...spsRows(r.rows), ['Together', unit(r.total, 'SPS')]],
      actions: `${btn('claim:back', 'Back', { disabled: off })}<span class="wallet-sign-pair">${ready ? '' : walletControlsHtml(D.player)}${btn('claim:sign', walletSignLabelHtml('Claim with', D.player), { kind: 'primary', disabled: off || !r.signing_enabled || !ready })}</span>` })}</div>`;
  }
  return `<div class="ww-claim">${rewardsHtml(D.wallet)}${claimHtml(D)}</div>`;
}

export function walletWindowHtml(D, { group, view, regionsOpen, query, blocked, open, phone = false, step = 'detail', harvestHtml, sharedNote, unprovableNote }) {
  const { tab, wallet, player } = D;
  const activity = lpActivity(tab, player);
  const busy = D.signing || Boolean(activity) || (tab === 'DEC' && (blocked || D.busy)) || (tab === 'SPS' && Boolean(D.claim.pending || D.claim.review || D.claim.busy));
  const views = viewsOf(tab, wallet);
  let regions = '', body = '', listing = false;
  const ask = shape => { listing = Boolean(regionsOpen) && !busy && shape.rows.length > CARDS; regions = regionsHtml({ ...shape, locked: busy, listOpen: regionsOpen, query }); };
  if (tab === 'DEC') {
    const names = new Map((wallet?.regions || []).map(row => [row.region_uid, row]));
    const rows = stakeRows(D).map(row => ({ uid: row.region_uid, name: String(names.get(row.region_uid)?.name || '').replace(/^\d+\s*-\s*/, ''),
      amount: row.error ? '<b class="is-warn">Not available</b>' : `${amountHtml(row.staked, 'DEC')}${Number(row.shortfall) > 0 ? `<small class="is-warn">${short(row.shortfall)} short</small>` : Number(row.surplus) > 0 ? `<small class="is-ok">${short(row.surplus)} surplus</small>` : '<small>No surplus</small>'}` }));
    const missing = stakeRows(D).filter(row => Number(row.shortfall) > 0).length;
    ask({ title: 'DEC staked in', rows, chosen: blocked ? D.pending.region_uid : D.review?.region_uid || null, hint: missing ? `<small class="is-warn">${missing} short</small>` : '' });
    body = blocked ? decOutcome(D, { harvestHtml, sharedNote }) : D.busy && D.signing ? `<div class="ww-outcome">${outcomeHtml({ title: 'Checking the figures', step: 0 })}</div>`
      : `${unprovableNote}${decForm(D)}` || (D.busy ? '' : '<p class="ww-note">You have no region with land or staked DEC.</p>');
  } else if (wallet) {
    lpSelectView(tab, player, view);
    const shape = lpRegions(tab, wallet, player, view);
    const held = (wallet.regions || []).filter(row => row.balances?.[tab] != null);
    const zero = held.filter(row => Number(row.balances[tab]) === 0 && row.plots_owned).length;
    if (shape) ask({ title: (view === 'pool' ? { from: 'Add to the pool from', into: 'Withdraw to' } : { from: 'Take it from', into: 'Put it in' })[shape.way], rows: view !== 'pool' ? shape.rows.map(row => balanceRow(row, tab)) : poolOrder(shape.rows.map(row => withPool(balanceRow(row, tab), tab, wallet)), shape.way, `${player}:${tab}:${Boolean(regionsOpen)}`), chosen: shape.chosen,
      extra: shape.way === 'from' && zero ? `<p class="ww-region ww-region-zero">${zero} ${zero === 1 ? 'region' : 'regions'} with 0</p>` : '' });
    else if (!ACCOUNT_ROWS.includes(tab)) ask({ title: 'In your regions', rows: held.filter(row => Number(row.balances[tab]) > 0).sort((a, b) => Number(b.balances[tab]) - Number(a.balances[tab])).map(row => balanceRow(row, tab)), chosen: undefined });
    if (activity) body = lpOutcome(tab, activity, player);
    else if (view === 'claim') body = lpNoteHtml(tab, player) + claimView(D);
    else if (view === 'send' && !SENDABLE.includes(tab)) body = `<p class="ww-note">Ceres cannot send ${esc(name(tab))} to another player.</p>`;
    else if (view === 'send' && !shape) body = `<p class="ww-note">You have no ${esc(name(tab))} to send.</p>`;
    else if (view === 'pool') body = lpNoteHtml(tab, player, 'pool') + positionHtml(tab, wallet, player);
    else if (views.length) body = swapHtml(tab, wallet, player) || `<p class="ww-note">You need a region with land before you can swap ${esc(name(tab))}.</p>`;
    else body = `<p class="ww-note">${wallet.swap ? `${esc(name(tab))} cannot be swapped, sent or put in a pool.` : 'Prices are not available right now.'}</p>`;
  }
  const issues = [D.error, tab !== 'DEC' ? (wallet?.issues || []).join(' ') : '', D.message].filter(Boolean);
  const loading = tab === 'DEC' ? D.busy && !D.data : D.walletBusy || !wallet;
  const staked = tab === 'DEC' ? wallet?.staked_dec?.overall : tab === 'SPS' ? wallet?.account?.SPSP : null;
  const total = tab === 'DEC' ? D.data?.balance ?? wallet?.account?.DEC : totalOf(tab, wallet);
  const x = btn('close', `<span class="ceres-btn__icon">${X_ICON}</span>`, { disabled: D.signing, extra: ' data-control-mode="icon" aria-label="Close"' });
  const inWallet = ACCOUNT_ROWS.includes(tab);
  const list = phone && step === 'list';
  // On a phone the way back, the name of the balance and Close stay on top; the main button of a form or result stays at the bottom (wallet.css).
  const head = !phone ? `<header class="ww-head"><div></div><h2 id="dec-title">Wallet</h2><div>${btn('refresh', 'Refresh', { disabled: D.busy || busy })}${x}</div></header>`
    : list ? `<header class="ww-head">${btn('refresh', `<span class="ceres-btn__icon">${REFRESH_ICON}</span>`, { disabled: D.busy || busy, extra: ' data-control-mode="icon" aria-label="Read balances again"' })}<h2 id="dec-title">Wallet</h2>${x}</header>`
    : `<header class="ww-head">${btn(listing ? 'regions:close' : 'step:list', `<span class="ceres-btn__icon">${BACK_ICON}</span>`, { disabled: D.signing, extra: ' data-control-mode="icon" aria-label="Back"' })}<h2 id="dec-title">${icon(tab)}<span>${esc(name(tab))}</span></h2>${x}</header>`;
  const tabs = views.length && !activity && !(tab === 'DEC' && blocked) ? viewTabs(views, view, busy) : '';
  return `${head}
    <div class="ww-body" data-step="${phone ? step : 'both'}">${listHtml(D, group, open)}<main class="ww-detail dec-drawer-content" data-view="${esc(view || '')}">
      <div class="ww-title ww-hero">${icon(tab)}<h3>${esc(name(tab))}</h3><dl><div><dt>${inWallet ? 'In your wallet' : 'In all your regions'}</dt><dd>${short(total)}</dd></div>${staked != null ? `<div><dt>Staked</dt><dd>${short(staked)}</dd></div>` : ''}${!phone || view === 'pool' ? poolShareHtml(tab, wallet) : ''}</dl></div>
      ${issues.map(text => `<p class="ww-note is-bad" role="alert">${esc(text)}</p>`).join('')}
      ${loading ? '<p class="ww-note" role="status"><span class="spinner" aria-hidden="true"></span> Reading your balances…</p>' : listing ? regions : activity && phone ? body : phone && tab !== 'DEC' ? `${tabs}${regions}${body}` : `${regions}${tabs}${body}`}</main></div>`;
}
// Typing in the region search only hides cards, so the field keeps its focus.
export function filterRegions(root, text) {
  const words = String(text || '').toLowerCase().split(/\s+/).filter(Boolean);
  let shown = 0;
  root.querySelectorAll('.ww-region-all [data-search]').forEach(card => { card.hidden = !words.every(word => card.dataset.search.includes(word)); if (!card.hidden) shown += 1; });
  const none = root.querySelector('.ww-none');
  if (none) none.hidden = shown > 0;
}
