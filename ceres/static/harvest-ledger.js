import { territorySlug } from './icons.js';
import { esc } from './format.js';
import { fmt2, tokenIcon, tokenLabel } from './harvest-state.js';

export function batchBadgeHtml(symbol, amount, kind, formatAmount = fmt2) {
  const icon = tokenIcon(symbol);
  const art = icon ? `<img src="${esc(icon)}" alt="">` : '<span class="hm-batch-icon-fallback" aria-hidden="true"></span>';
  const range = amount != null && typeof amount === 'object';
  const signedAmount = (value) => `${kind === 'cost' || value < 0 ? '−' : '+'}${formatAmount(Math.abs(value))}`;
  const number = amount == null ? '<span class="hm-placeholder hm-placeholder-amount" aria-hidden="true"></span>'
    : esc(range ? `${signedAmount(amount.min)} to ${signedAmount(amount.max)}` : signedAmount(amount));
  const loss = kind === 'net' && (range ? amount.min < 0 && amount.max <= 0 : amount < 0);
  const name = tokenLabel(symbol);
  return `<span class="hm-batch-badge is-${kind}${loss ? ' is-loss' : ''}${range ? ' is-range' : ''}" data-resource="${esc(symbol)}"><span class="hm-batch-icon">${art}</span><span class="hm-batch-name" title="${esc(name)}">${esc(name)}</span><span class="hm-batch-number">${number}</span></span>`;
}

export function batchLedgerRows(received, costs, net, labels = ['received', '− costs', '= net']) {
  const spacer = '<span class="hm-batch-toggle-spacer" aria-hidden="true"></span>';
  return `<div class="hm-batch-ledger-line"><span class="hm-batch-ledger-label">${esc(labels[0])}</span>${received}${spacer}</div><div class="hm-batch-ledger-line"><span class="hm-batch-ledger-label">${esc(labels[1])}</span>${costs}${spacer}</div><div class="hm-batch-ledger-line is-net"><span class="hm-batch-ledger-label">${esc(labels[2])}</span>${net}${spacer}</div>`;
}

export function batchSlotsHtml(resources, values, visibleResources = resources, kind = 'net', loading = false, showZero = [], formatAmount = fmt2) {
  return `<div class="hm-batch-viewport"><div class="hm-batch-slots">${resources.map((symbol) => {
    if (!visibleResources.includes(symbol)) return `<span class="hm-batch-badge is-empty" data-resource="${esc(symbol)}" aria-hidden="true"></span>`;
    if (loading) return batchBadgeHtml(symbol, null, 'skeleton');
    const value = values[symbol];
    return value == null || (value === 0 && !showZero.includes(symbol)) ? `<span class="hm-batch-badge is-empty" data-resource="${esc(symbol)}" aria-hidden="true"></span>` : batchBadgeHtml(symbol, value, kind, formatAmount);
  }).join('')}</div></div>`;
}

export function batchRegionPlaqueHtml(number, regionUid) {
  const slug = territorySlug({ PNW: 'Pristine Northwest', BRL: 'Broken Lands', LOP: 'Land of Prosperity', CEF: 'Central Fire', WNE: 'Wild Northeast', GLL: 'Great Lowlands', SHC: 'Shimmering Coasts' }[String(regionUid).split('-')[1]]);
  return `<span class="ch-plot-badge hm-batch-plaque${slug ? ` territory-${slug}` : ''}">${esc(number)}</span>`;
}

export function batchRegionLedgerHtml({ leading, expandedLeading = leading, received, costs, net, actions, open, costsOnly = false, labels }) {
  const line = (label, content, control = '') => `<div class="hm-batch-region-line">${label}${content}${control || '<span class="hm-batch-toggle-spacer" aria-hidden="true"></span>'}</div>`;
  if (!open) return line(leading, net, actions);
  if (costsOnly) return line(leading, net, actions) + line('<span class="hm-batch-ledger-label">Costs</span>', costs);
  if (labels) {
    const label = index => `<span class="hm-batch-ledger-label">${esc(labels[index])}</span>`;
    return line(`<div class="hm-batch-expanded-leading">${expandedLeading}${label(0)}</div>`, received, actions)
      + line(label(1), costs) + line(label(2), net);
  }
  return line(expandedLeading, received, actions)
    + line('<span aria-hidden="true"></span>', costs)
    + line('<span aria-hidden="true"></span>', net);
}

export function batchTotalHtml(title, status, toggle, lines) {
  return `<section class="hm-batch-total" aria-label="Total net after tax and costs"><div class="hm-batch-total-head"><h3>${title}</h3><span class="hm-batch-head-status" role="status" aria-live="polite">${status}</span>${toggle}</div><div class="hm-batch-total-ledger">${lines}</div></section>`;
}

export function batchRegionBreakdownHtml(content, view) {
  return `<details class="hm-batch-regions hm-region-breakdown" data-hm-region-breakdown="${view}"><summary><span class="ceres-chevron" aria-hidden="true"></span>Region breakdown</summary>${content}</details>`;
}
