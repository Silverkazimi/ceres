// Draws the run of changes-run-state.js with the shared signing screen, and says what each transaction contains.
import { buildingArtPath, worksiteTileArtPath } from './art.js';
import { BOARD } from './board.js';
import { buildingItemLabel } from './building-preview.js';
import { activeChainInputs } from './combine-chain.js';
import { changeSlotLabel, changeThumbHtml, plotBadgeHtml } from './checkout.js';
import { changesRun, hasChangesRun } from './changes-run-state.js';
import { editorCardImageHtml } from './editor.js';
import { esc, num } from './format.js';
import { workOrderIconHtml } from './harvest-state.js';
import { operationDetailsHtml } from './operations.js';
import { plotLockSvg } from './plot-lock.js';
import { nameTheSigner, signingRunHtml, transactionLinkHtml } from './signing-run.js';
import { walletClockHtml, walletControlsHtml, walletKind, walletName } from './wallet.js';

export const CHANGES_WORDS = { confirmed: 'Confirmed', failed: 'Not applied' };
const picture = src => (src ? `<img src="${esc(src)}" alt="">` : '');
const plotRow = deedUid => BOARD?.plots?.find(row => row.deed_uid === deedUid);
const badge = deedUid => plotBadgeHtml(plotRow(deedUid), deedUid, { static: true });
const VERB = { unstake: 'Unstake', replace: 'Replace' };

function moveParts(entries) {
  return entries.map(entry => ({ icon: changeThumbHtml(entry, plotRow(entry.deed_uid)), name: entry._asset_name || entry._asset?.name || 'Card',
    what: `${VERB[entry.action] || 'Stake'} · ${changeSlotLabel(entry)}`, place: badge(entry.deed_uid) }));
}

// One part is the large picture itself; several are listed under it.
function fromParts(parts, several) {
  const [first] = parts;
  if (parts.length !== 1) return { icon: first?.icon || '', name: several, parts };
  return { icon: first.icon, name: first.name, place: first.place, parts: [], facts: [['Change', esc(first.what)], ['Plot', first.place]] };
}

export function cardsItem(chunk, index, entries, builds) {
  const parts = [...moveParts(entries), ...[...builds].map(([deedUid, target]) => ({ icon: picture(worksiteTileArtPath(target, plotRow(deedUid)?.terrain)),
    name: `${target.replace(/^\w/, letter => letter.toUpperCase())} worksite`, what: 'Build', place: badge(deedUid) }))];
  const plots = [...new Set([...entries.map(entry => entry.deed_uid), ...builds.keys()])];
  const count = parts.length || chunk.operations?.length || 0;
  return { id: `cards:${index}`, order: [0, index], label: 'Changes on your plots', place: plots.length === 1 ? badge(plots[0]) : `<small>${plots.length || count} plots</small>`,
    ...fromParts(parts, `${count} change${count === 1 ? '' : 's'}`), operations: chunk.operations };
}

export function combineItem(review, index) {
  const { card, expected } = review.plan;
  return { id: `combine:${review.id}`, order: [1, index], art: 'card', icon: editorCardImageHtml(card), name: card.name, label: 'Combine', place: '<small>Combine</small>',
    facts: [['Copies combined', num(activeChainInputs(review.plan).length)], ['Result', `Level ${num(expected.level)} · CC ${num(expected.bcx)}`], ['Base PP', num(expected.base_pp)]],
    operations: review.build?.operation ? [review.build.operation] : [] };
}

const PHASES = { power: 0, foreman: 1, build: 2, staff: 3 };
export function buildingItem(deedUid, build, phase, phaseLabel, moves, index) {
  const base = { id: `building:${deedUid}:${phase}`, order: [2, index, PHASES[phase] ?? 1], label: `For ${build.targetLabel || build.target}`, place: badge(deedUid) };
  if (phase !== 'build') return { ...base, ...fromParts(moveParts(moves), phaseLabel), operations: [] };
  const { material_funding: materials = [], dec_funding: dec } = build.fundingQuote || {};
  const costs = [...(dec?.construction_dec > 0 ? [{ symbol: 'DEC', required: dec.construction_dec }] : []), ...materials].filter(cost => cost.required > 0);
  return { ...base, icon: picture(buildingArtPath(build.building?.name, build.level)), name: build.targetLabel || build.target, label: 'Build', operations: build.pendingOperations || [],
    facts: [['Plot', badge(deedUid)], ...(dec?.top_up > 0 ? [['DEC staked on the plot', num(dec.top_up, 3)]] : [])],
    costs: costs.map(cost => ({ icon: workOrderIconHtml(cost.symbol, ''), amount: num(cost.required, 3), name: { BIB: 'Building in a Box', TC: 'Time Crystals' }[cost.symbol] || buildingItemLabel(cost.symbol) })) };
}

export function worksiteItem(deedUid, build, index, operations = []) {
  return { id: `worksite:${deedUid}`, order: [3, index], icon: picture(worksiteTileArtPath(build.target, plotRow(deedUid)?.terrain)), name: build.targetLabel || build.target, label: 'Build worksite',
    place: badge(deedUid), facts: [['Plot', badge(deedUid)], ...(build.timeCrystals ? [['Time Crystals', num(build.timeCrystals)]] : [])], operations };
}

export function lockItem(deedUid, lock, index) {
  const locks = lock.action === 'lock';
  return { id: `lock:${deedUid}`, order: [4, index], icon: plotLockSvg(locks), name: locks ? 'Lock deed' : 'Unlock deed', label: 'Deed', place: badge(deedUid), operations: [],
    facts: [['Plot', badge(deedUid)], ['Key', 'Active key'], ...(lock.lockDays ? [['Unlock delay', `${num(lock.lockDays)} days`]] : [])] };
}

// The rows of a finished run also stand above the work orders that follow it.
export function changesRunItems() {
  const run = changesRun();
  return (run?.items || []).map(item => ({ ...item, amount: '', words: { ...CHANGES_WORDS, ...item.words }, state: !run.busy && item.state === 'waiting' ? 'unsigned' : item.state,
    exact: item.operations?.length ? operationDetailsHtml(item.operations) : '' }));
}

export function changesRunView(ordersNext = 0) {
  if (!hasChangesRun()) return null;
  const run = changesRun(), items = changesRunItems(), { busy } = run, total = items.length, app = walletName(run.account);
  const wrong = items.findIndex(item => ['failed', 'unknown'].includes(item.state));
  const chosen = items.findIndex(item => item.id === (busy ? run.activeId : run.shownId));
  const at = chosen >= 0 ? chosen : Math.max(wrong, 0);
  const item = items[at];
  const count = state => items.filter(entry => entry.state === state).length;
  const done = count('confirmed'), open = count('sent') + count('unknown');
  const title = busy ? { checking: 'Checking before signing', wallet: `Approve in ${app}`, sent: 'Waiting for the game', confirmed: 'Confirmed. Preparing the next one' }[item.state] || 'Starting'
    : done === total ? total === 1 ? 'Confirmed' : `All ${total} transactions confirmed`
      : count('failed') ? total === 1 ? item.words.failed : `${done} of ${total} transactions confirmed`
        : open ? 'Waiting for the game' : `${done} of ${total} transactions confirmed`;
  const tone = busy ? 'wait' : done === total ? 'good' : count('failed') ? 'bad' : 'wait';
  const text = item.state === 'wallet' ? `Compare this with what ${app} shows.` : nameTheSigner(item.text, app) || (!busy && item.state === 'unsigned' ? 'Not signed. It stays in Changes.' : '');
  return {
    summary: total === 1 ? 'One transaction' : busy ? `Transaction ${at + 1} of ${total}` : `${total} transactions`,
    body: `<div data-ch-key="order-run" data-order-run>${signingRunHtml({ items, at, title, tone, busy, text, spin: open > 0, listLabel: 'Transactions',
      step: { checking: 0, wallet: 1, sent: 2, confirmed: 3 }[item.state] ?? null,
      clock: busy && item.state === 'wallet' ? walletClockHtml(item.since) : '',
      wallet: busy && item.state === 'wallet' && walletKind(run.account) !== 'keychain' ? walletControlsHtml(run.account, 'order-run', { compactRequest: true }) : '' })}</div>`,
    foot: `${busy ? `<span class="hm-note">${ordersNext ? `Then ${ordersNext} work order${ordersNext === 1 ? '' : 's'}. Keep this window open for ${ordersNext === 1 ? 'it' : 'them'}.` : 'Signing goes on if you close this window.'}</span>` : transactionLinkHtml(item.txId)}<span class="hm-btns">${
      busy ? '' : `<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-order-run-close="1">${done === total ? 'Done' : 'Close'}</button>`}</span>`,
  };
}
