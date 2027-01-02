// Signs several work orders in a row, up to four in one approval. A split and repeated orders both end here.
// The plan is the review: an order is only handed to the wallet when the server's operation says exactly what the plan showed.
import { playerQueryAppend } from './board.js';
import { requestBroadcastThroughGate } from './broadcast-gate.js';
import { confirmAction, registerReview } from './shared-confirmer.js';
import { walletAsk } from './wallet.js';
import { checkBuildingTransaction } from './worksite.js';

export const ORDERS_PER_APPROVAL = 4; // the server's MAX_BATCH_ORDERS
const LATER_MS = 15 * 60 * 1000;      // the same allowance a single order has
const RESULT_MS = 90 * 1000;          // then the next approval goes on while Ceres keeps looking for this result
const LATE = Symbol('late');

export const approvalsFor = count => Math.ceil(count / ORDERS_PER_APPROVAL);
/* * What may be planned again. A sent order without a result is never among them: it can still be placed. */
export const unplaced = run => run.items.filter(item => ['failed', 'unsigned', 'waiting'].includes(item.state));

export function newRun(orders, { player, plannedAt }) {
  return { id: crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`, player, plannedAt, at: 0, nonces: new Set(), busy: true, title: '', text: '', tone: 'wait', step: 0, asked: null, timedOut: null,
    items: orders.map((order, index) => ({ id: String(index), order, state: 'waiting', text: '', txId: null })) };
}

// An order waits for the player and for the approvals before it. That much later it may also finish, and 15 minutes.
const latestFinish = (run, order) => new Date(order.finish + LATER_MS + Math.max(0, Date.now() - run.plannedAt)).toISOString();

function wantedOrder(run, order) {
  return { symbol: order.symbol, qty: order.gross, plot_id: Number(order.plotId), own: order.own, source_region_uid: order.source,
    ...(order.dest ? { dest_region_uid: order.dest } : {}), ...(order.own ? {} : { max_rent_int: order.rentInt }), max_end_date: latestFinish(run, order) };
}

/* * Whether this operation is the reviewed order and nothing else. */
export function isReviewedOrder([kind, body] = [], wanted, player) {
  let sent;
  try { sent = JSON.parse(body.json); } catch { return false; }
  return kind === 'custom_json' && body.id === 'sm_place_work_order' && body.required_auths?.length === 1 && body.required_auths[0] === player
    && ['plot_id', 'symbol', 'qty', 'source_region_uid', 'dest_region_uid', 'max_rent_int'].every(key => (sent[key] ?? null) === (wanted[key] ?? null))
    && !sent.time_crystals && Date.parse(sent.max_end_date) <= Date.parse(wanted.max_end_date);
}

async function preview(wanted) {
  const response = await fetch(playerQueryAppend('/api/work-orders/batch-preview'), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ orders: wanted }) });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'The check is unavailable. Try again.');
  return answer;
}

/* *
 * Runs to the end, to the first approval that was not given, or until `stillOpen` says no. `draw` shows every change.
 * `otherOrder(nonces)` names an order outside this run that has no result yet; nothing is signed on top of it.
 * `placed(item)` hears about each order the game accepted, also one whose result arrives late. */
export async function signRun(run, { stillOpen, draw, placed = () => {}, itemName, otherOrder = () => '' }) {
  const count = approvalsFor(run.items.length);
  const say = (title, text, state = {}) => { Object.assign(run, { title, text, asked: null, timedOut: null, tone: 'wait' }, state); draw(); };
  const mark = (items, state, text = '') => items.forEach(item => Object.assign(item, { state, text }));
  const stop = () => { mark(run.items.filter(item => ['waiting', 'checking', 'wallet'].includes(item.state)), 'unsigned'); };
  for (let index = 0; index < count; index += 1) {
    const name = count > 1 ? `Approval ${index + 1} of ${count}` : '';
    let group = run.items.slice(index * ORDERS_PER_APPROVAL, (index + 1) * ORDERS_PER_APPROVAL);
    run.at = index * ORDERS_PER_APPROVAL;
    let txId = null, sent = false;
    try {
      let answer, wanted;
      while (group.length) {
        mark(group, 'checking');
        say('Checking the buildings once more…', name, { step: 0 });
        wanted = group.map(item => wantedOrder(run, item.order));
        answer = await preview(wanted);
        if (!answer.problems?.length) break;
        // One building that no longer fits must not hold up the other orders.
        for (const { index: at, reason } of answer.problems) mark([group[at]], 'failed', reason);
        group = group.filter(item => item.state === 'checking');
      }
      if (!group.length) { draw(); continue; }
      const short = answer.order_funding?.find(item => item.shortfall !== 0);
      if (!answer.order_ready) { mark(group, 'failed', short ? `Not enough ${itemName(short.symbol)}.` : 'Your stock could not be read.'); draw(); continue; }
      const operations = answer.chunks?.[0]?.operations;
      if (answer.account !== run.player || answer.key_tier !== 'Active' || operations?.length !== group.length
          || !operations.every((operation, at) => isReviewedOrder(operation, wanted[at], run.player))) throw new Error('The check did not match the plan. Nothing was sent.');
      const { actionId } = await registerReview(run.player, operations, { reviewKey: `order-batch:${run.id}:${index}` });
      if (!actionId) throw new Error('Could not register the orders for signing. Try again.');
      if (!stillOpen()) { stop(); break; }
      const other = otherOrder(run.nonces);   // also one from another tab
      if (other) throw new Error(other);
      operations.forEach(([, body]) => run.nonces.add(JSON.parse(body.json).n));
      const ask = walletAsk(group.length > 1 ? 'the orders' : 'the order', 'Active');
      mark(group, 'wallet');
      say(ask.title, [name, ask.text].filter(Boolean).join('. '), { step: 1, asked: Date.now() });
      try {
        ({ txId } = await requestBroadcastThroughGate(run.player, operations, () => {}, 'Active', { actionId, reviewedWorkOrderApp: answer.work_order_app }));
      } catch (error) {
        if (!error?.ambiguousBroadcast && !error?.inclusionUnobserved) throw error;
        txId = error.txId || null;
      }
      sent = true;
      const mine = group;
      mine.forEach(item => { item.txId = txId; });
      mark(mine, 'sent');
      say(txId ? 'Sent. Waiting for the game…' : 'Checking whether it was sent…', name, { step: 2 });
      const settled = confirmAction({ account: run.player, operations, txId, check: (id, { signal, operations: carried } = {}) => checkBuildingTransaction(run.player, carried || operations, id, signal),
        onUpdate: update => { if (run.at === index * ORDERS_PER_APPROVAL && run.busy && update.state === 'pending' && update.timedOut) say('The request timed out', update.message, { step: 1, timedOut: update.timedOut }); } })
        .then(result => { settle(mine, result, mark); mine.filter(item => item.state === 'confirmed').forEach(placed); if (!run.busy) finish(run); draw(); return result; });
      const result = await Promise.race([settled, new Promise(resolve => { setTimeout(resolve, RESULT_MS, LATE); })]);
      if (result === LATE) { settled.catch(() => {}); mark(mine, 'unknown', 'No result yet. Ceres keeps checking.'); draw(); }
      else if (result.state === 'never-sent') { run.declined = result.walletError || ''; stop(); break; }
    } catch (error) {
      // Once sent, an order without a clear answer stays open and is never offered again.
      if (sent) mark(group, 'unknown', 'The result is not known yet.');
      else { mark(group, 'unsigned'); run.declined = error.message || ''; }
      stop();
      break;
    }
    if (!stillOpen()) { stop(); break; }
  }
  finish(run);
  draw();
}

function settle(group, result, mark) {
  const outcomes = result.result?.op_outcomes || [];
  if (result.state === 'confirmed') mark(group, 'confirmed');
  else if (result.state === 'never-sent') mark(group, 'unsigned');
  else group.forEach((item, at) => {
    const own = outcomes[at];
    if (own?.outcome === 'done') mark([item], 'confirmed');
    else if (own?.outcome === 'refused') mark([item], 'failed', own.error || 'The game refused it without a reason.');
    else mark([item], 'unknown', 'The game gave no answer for this order.');
  });
  group.forEach(item => { item.txId = result.txId || item.txId; });
}

function finish(run) {
  const count = state => run.items.filter(item => item.state === state).length;
  const done = count('confirmed'), open = count('unknown') + count('sent'), all = run.items.length;
  const rest = all - done - open;
  const text = [open ? `${open} ${open === 1 ? 'has' : 'have'} no result yet. Check Harvest, Work Orders before you order again.` : '',
    rest ? `${rest} ${rest === 1 ? 'was' : 'were'} not placed.` : '', rest && run.declined ? run.declined.replace(/[.\s]+$/, '') + '.' : ''].filter(Boolean).join(' ');
  Object.assign(run, { busy: false, asked: null, timedOut: null, step: done === all ? 3 : null, tone: done === all ? 'good' : done || open ? 'wait' : 'bad',
    title: done === all ? (all === 1 ? 'Work order placed' : `All ${all} work orders placed`) : done ? `${done} of ${all} work orders placed` : open ? 'The result is still open' : 'No work order was placed',
    text: text || 'You find them in Harvest, Work Orders.' });
}
