// The frame of a step-by-step screen that fills the window (New work order, Rent settings), and its result box.
import { initCustomSelect } from './customSelect.js';
import { esc } from './format.js';
import { HIVE_TX_EXPLORER } from './operations.js';

const X_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
const CHECK_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l5 5L19 7"/></svg>';
const ALERT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M12 5v9M12 19v.01"/></svg>';

// Escape closes an open filter list first; only then does it close the screen.
// The styles load once, ahead of the first screen, so that a screen never shows unstyled.
let styles;
export function stepScreenStyles() {
  styles ||= new Promise(resolve => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = '/static/order-screen.css';
    link.onload = link.onerror = resolve;
    document.head.append(link);
  });
  return styles;
}

export function buildStepScreen(name, { onClose, onClick, onSubmit, onChange }) {
  const overlay = document.createElement('div');
  overlay.id = `${name}-overlay`;
  overlay.className = 'harvest-overlay os-screen';
  overlay.hidden = true;
  overlay.setAttribute('role', 'dialog');
  overlay.setAttribute('aria-modal', 'true');
  overlay.setAttribute('aria-labelledby', `${name}-title`);
  overlay.innerHTML = `<header class="os-head"><span data-os-back></span><div><h2 id="${name}-title" tabindex="-1"></h2><p data-os-text></p></div>
    <button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-control-mode="icon" data-os-action="close" aria-label="Close"><span class="ceres-btn__icon">${X_ICON}</span></button></header><main class="os-main"></main>`;
  let escapeClosesList = false;
  overlay.addEventListener('keydown', event => {
    escapeClosesList = event.key === 'Escape' && Boolean(overlay.querySelector('.csel-trigger[aria-expanded="true"]'));
  }, true);
  overlay.addEventListener('keydown', event => {
    if (event.key === 'Escape' && escapeClosesList) { event.preventDefault(); event.stopPropagation(); return; }
    if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); event.stopPropagation(); onClose(); return; }
    if (event.key !== 'Tab') return;
    const focusable = [...overlay.querySelectorAll('button:not([disabled]):not([tabindex="-1"]), a[href], input:not([disabled])')].filter(item => item.getClientRects().length);
    const edge = event.shiftKey ? focusable[0] : focusable.at(-1);
    // The title takes focus on every step but is no Tab stop, so Shift+Tab from it must turn around as well.
    if (document.activeElement === edge || (event.shiftKey && document.activeElement?.id === `${name}-title`)) { event.preventDefault(); (event.shiftKey ? focusable.at(-1) : focusable[0]).focus(); }
  });
  overlay.addEventListener('click', onClick);
  overlay.addEventListener('submit', onSubmit);
  overlay.addEventListener('input', onChange);
  overlay.addEventListener('change', onChange);
  document.body.appendChild(overlay);
  return overlay;
}

// Parts that the screens share

export const cell = (label, html, right = false) => `<td data-label="${label}"${right ? ' class="is-number"' : ''}>${html}</td>`;

// A filter that takes several choices. Its first, empty option clears it.
export function multiHtml(name, label, empty, options, chosen, closed = empty) {
  return `<select multiple data-os="${name}" data-empty-label="${esc(closed)}" aria-label="${label}"><option value="">${esc(empty)}</option>`
    + options.map(([key, text]) => `<option value="${esc(key)}"${chosen.includes(key) ? ' selected' : ''}>${esc(text)}</option>`).join('') + '</select>';
}
export function initStepSelects(overlay, options = () => ({})) {
  overlay.querySelectorAll('select').forEach(select => {
    initCustomSelect(select, { ariaLabel: select.getAttribute('aria-label'), ...options(select) });
    select.hidden = true;
  });
  overlay.querySelectorAll('.csel-trigger').forEach(trigger => { trigger.dataset.controlDensity = 'comfortable'; });
}

// A list with as many rows as the window has room for. A phone shows 20 rows a page and scrolls.
const ROW_HEIGHTS = { list: 52, large: 88, dense: 43 };
export const PAGER_HEIGHT = 60;
export function pagedTable(overlay, kind, headings, rows, { taken = 0, paged = true } = {}) {
  const phone = document.documentElement.classList.contains('ceres-lw-le-1279');
  const free = (overlay?.querySelector('.os-main')?.clientHeight || 600) - (overlay?.querySelector('.os-filters')?.offsetHeight || 0) - 92 - taken;
  const fit = height => Math.max(1, Math.floor(height / ROW_HEIGHTS[kind]));
  const size = !paged ? rows.length : phone ? 20 : rows.length <= fit(free) ? fit(free) : fit(free - PAGER_HEIGHT);
  return { size, html: shown => `<div class="os-table is-${kind}" style="--rows:${shown.length}"><table><thead><tr>${headings.map(([name, right]) => `<th scope="col"${right ? ' class="is-number"' : ''}>${name}</th>`).join('')}</tr></thead><tbody>${shown.join('')}</tbody></table></div>` };
}

// One large box that says how signing goes: amber while waiting (`wait`) or still unknown (`warn`), green when it worked (`good`)
// red when it did not (`bad`).
// `step` (0 check, 1 approve, 2 game, 3 all done) adds the three signing steps: green behind, the box's colour now, grey ahead.
// `title` and `text` are plain text; `picture`, `rows` ([name, html]), `actions`, `wallet` and `clock` are finished HTML.
const STEPS = ['Check', 'Approve', 'Game confirms'];
export function outcomeHtml({ title, text = '', tone = 'wait', step = null, picture = '', rows = [], txId = null, wallet = '', clock = '', actions = '' }) {
  const icon = { wait: '<span class="spinner" aria-hidden="true"></span>', good: CHECK_ICON }[tone] || ALERT_ICON;
  const link = /^[a-f0-9]{40}$/i.test(txId || '') ? `<a href="${HIVE_TX_EXPLORER(txId)}" target="_blank" rel="noopener noreferrer">View transaction</a>` : '';
  const steps = step === null ? '' : `<ol class="os-steps" aria-label="Signing steps">${STEPS.map((name, index) =>
    `<li${index < step ? ' class="is-done"' : index === step ? ' aria-current="step"' : ''}><span aria-hidden="true">${index < step ? CHECK_ICON : index + 1}</span>${name}${index < step ? '<span class="sr-only"> done</span>' : ''}</li>`).join('')}</ol>`;
  return `<section class="os-outcome" data-tone="${tone}"><div class="os-outcome-head" role="${tone === 'bad' ? 'alert' : 'status'}">${icon}<h3>${esc(title)}</h3>${clock}</div><div class="os-outcome-body">${steps}${picture}${text ? `<p>${esc(text)}</p>` : ''}${
    rows.length ? `<dl>${rows.map(([name, value]) => `<div><dt>${name}</dt><dd>${value}</dd></div>`).join('')}</dl>` : ''}${wallet}${link || actions ? `<div class="os-outcome-foot">${link}${actions}</div>` : ''}</div></section>`;
}
