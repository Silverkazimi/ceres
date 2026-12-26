import { buildingItemLabel } from './building-preview.js';
import { esc, formatPlotLabel, humanizeInstant, num } from './format.js';
import { serverNowMs, subscribeTick, workOrderIconHtml } from './harvest-state.js';
import { tooltipIconPath } from './icons.js';
import { tipAttrs } from './tooltip.js';
import { refreshWorkOrderQueue, workOrderProgress, workOrderQueue, workOrderQueueNeedsRead } from './work-order-queue.js';

const wholePlot = { wholePlot: true };
const visible = new Set();
const observed = new WeakSet();
const rendered = new WeakMap();
const requests = new Set();
const sortCounts = new Map();
let refreshSortedRows;
let nextOffscreenRead = 0;
let ticking = false;
let observer;

const statuses = {
  2: { rank: 0, label: 'In progress' },
  3: { rank: 1, label: 'Queued' },
  1: { rank: 2, label: 'Ready to claim' },
};

function visibleOrder(order) {
  return Boolean([1, 2, 3].includes(order.status) && order.item_symbol);
}

function sortedOrders(queue) {
  return queue.filter(visibleOrder).sort((a, b) =>
    statuses[a.status].rank - statuses[b.status].rank
    || (Date.parse(a.start_date) || 0) - (Date.parse(b.start_date) || 0)
    || a.work_order_id - b.work_order_id);
}

function queueCount(deedUid) {
  return workOrderQueue(deedUid, wholePlot)?.filter(visibleOrder).length ?? null;
}

export function boardWorkOrderCount(row) {
  return row.building ? queueCount(row.deed_uid) : 0;
}

function startQueueTicker() {
  if (ticking) return;
  ticking = true;
  subscribeTick(syncVisibleQueues);
}

export function trackBoardWorkOrderSort(rows, onChanged) {
  sortCounts.clear();
  for (const row of rows) {
    if (row.building) sortCounts.set(row.deed_uid, queueCount(row.deed_uid));
  }
  refreshSortedRows = onChanged;
  if (sortCounts.size) startQueueTicker();
}

export function boardOrderIconsHtml(queue, label, now) {
  const orders = sortedOrders(queue);
  if (!orders.length) return '';
  const items = orders.map(order => {
    const name = buildingItemLabel(order.item_symbol);
    const quantity = order.total_quantity == null ? '' : `${num(order.total_quantity, 2)} `;
    const end = order.status !== 1 ? humanizeInstant(order.end_date) : null;
    return {
      icon: tooltipIconPath('resource', String(order.item_symbol).toLowerCase()),
      name: quantity + name,
      effect: statuses[order.status].label + (end ? ` · ${order.status === 3 ? 'Estimated finish' : 'Finishes'} ${end.absolute}` : ''),
    };
  });
  const progress = orders[0].status === 2 ? workOrderProgress(orders[0], now) : null;
  return `<span class="board-order-icons" tabindex="0"${tipAttrs({ title: `Work orders · ${label}`, items })}>${orders.map((order, index) => {
    const charging = index === 0 && progress != null;
    return `<span class="board-order-icon${charging ? ' is-active' : ''}" aria-hidden="true"${charging ? ` style="--order-charge:${progress}%"` : ''}>${workOrderIconHtml(order.item_symbol, 'board-order-item-art')}</span>`;
  }).join('')}</span>`;
}

export function boardWorkOrderCellHtml(row, show = true) {
  if (!show || !row.building || document.documentElement.dataset.land199 !== 'true') {
    return '';
  }
  const queue = workOrderQueue(row.deed_uid, wholePlot);
  const label = formatPlotLabel(row.plot);
  return `<td class="col-num col-w-production" data-board-orders="${esc(row.deed_uid)}" data-plot-label="${esc(label)}">${queue ? boardOrderIconsHtml(queue, label, serverNowMs()) : ''}</td>`;
}

function paint(cell, queue, now) {
  if (rendered.get(cell) !== queue) {
    cell.innerHTML = queue ? boardOrderIconsHtml(queue, cell.dataset.plotLabel, now) : '';
    rendered.set(cell, queue);
  }
  const ring = cell.querySelector('.board-order-icon.is-active');
  if (!ring) return;
  const active = queue.find(order => order.status === 2 && order.item_symbol);
  if (!active) return;
  const progress = workOrderProgress(active, now);
  if (progress != null) ring.style.setProperty('--order-charge', `${progress}%`);
}

function readQueue(deedUid, cell) {
  if (requests.size >= 2 || requests.has(deedUid) || !workOrderQueueNeedsRead(deedUid, wholePlot)) return false;
  requests.add(deedUid);
  refreshWorkOrderQueue(deedUid, wholePlot).then(() => {
    if (cell && visible.has(cell) && cell.isConnected) paint(cell, workOrderQueue(deedUid, wholePlot), serverNowMs());
  }).catch(() => {}).finally(() => requests.delete(deedUid));
  return true;
}

function syncVisibleQueues(now) {
  if (document.hidden) return;
  for (const cell of visible) {
    if (!cell.isConnected || !cell.dataset.boardOrders) {
      visible.delete(cell);
      observer.unobserve(cell);
      observed.delete(cell);
      continue;
    }
    const deedUid = cell.dataset.boardOrders;
    paint(cell, workOrderQueue(deedUid, wholePlot), now);
    readQueue(deedUid, cell);
  }
  let changed = false;
  for (const [deedUid, previous] of sortCounts) {
    const count = queueCount(deedUid);
    if (count !== previous) {
      sortCounts.set(deedUid, count);
      changed = true;
    }
    // Visible rows keep priority. Leave capacity in the plot-read limit for plot opens and actions.
    if (count === null && now >= nextOffscreenRead && readQueue(deedUid)) nextOffscreenRead = now + 3000;
  }
  if (changed) refreshSortedRows?.();
}

export function observeBoardWorkOrderCell(row) {
  const cell = row.querySelector('[data-board-orders]');
  if (!cell || observed.has(cell) || !window.IntersectionObserver) return;
  if (!observer) {
    observer = new IntersectionObserver(entries => {
      for (const { target, isIntersecting } of entries) {
        if (isIntersecting && target.isConnected) visible.add(target);
        else visible.delete(target);
        if (!target.isConnected) { observer.unobserve(target); observed.delete(target); }
      }
      syncVisibleQueues(serverNowMs());
    });
    startQueueTicker();
  }
  observed.add(cell);
  observer.observe(cell);
}
