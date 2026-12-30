import { BOARD } from './board.js';
import { esc, humanizeInstant } from './format.js';
import { constructionCardHtml } from './construction-card.js';
import { worksiteOverflowWorkers } from './worksite.js';

// One item per plot with a construction that has something to wait for or to sign: 'building' (ready later) or 'feed' (finished).
// (maintainer): a STALLED build (no PP, no timer, nothing to sign) is a state of the plot with its own Stalled badge, not a change: it never appears in Changes.
export function constructionItems(plots = BOARD?.plots || [], now = Date.now()) {
  const out = [];
  for (const row of plots) {
    const change = row?.pending_change;
    const completion = row?.worksite_completion || null;
    if (!row?.deed_uid || (!completion && change?.kind !== 'worksite_change')) continue;
    if (!completion && change.stalled) continue;
    const readyAt = completion?.ready_at || change?.ready_at || null;
    const readyMs = readyAt ? Date.parse(readyAt) : NaN;
    const kind = completion || (Number.isFinite(readyMs) && readyMs <= now) ? 'feed' : 'building';
    out.push({ deedUid: row.deed_uid, row, kind, resource: completion?.to || change?.to, toLabel: completion?.to_label || change?.to_label || change?.to || 'Worksite', readyAt, grainCost: completion?.grain_cost ?? null });
  }
  return out;
}

export function constructionModel(plots = BOARD?.plots || []) {
  const items = constructionItems(plots);
  return { items, waiting: items.filter(item => item.kind === 'building'), byDeed: new Map(items.map(item => [item.deedUid, item])) };
}

export function constructionRowHtml(item, plotBadge) {
  if (!item) return '';
  const card = (action, status, tone, controls) => constructionCardHtml({
    row: item.row, label: item.toLabel, resource: item.resource ?? item.row?.pending_change?.to, action, kind: item.kind, plotBadge,
    status: `<span class="checkout-move-status ch-status ${tone}">${status}</span>`, controls,
  });
  if (item.kind === 'building') {
    const when = humanizeInstant(item.readyAt, { compactDate: true });
    return card('Under construction', when ? `Finishes <time datetime="${esc(item.readyAt)}">${esc(when.absolute)}</time> · ${esc(when.relative)}` : 'Finish time unavailable', 'is-waiting');
  }
  const count = worksiteOverflowWorkers(item.row).length;
  return card('Finish construction', count ? `Unstake ${count} ${count === 1 ? 'worker' : 'workers'} first` : 'Review the next step', 'is-waiting',
    `<div class="ch-construction-controls"><button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable"
      data-construction-review="${esc(item.deedUid)}">Review completion</button></div>`);
}
