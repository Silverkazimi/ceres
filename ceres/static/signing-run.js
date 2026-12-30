// Signing several transactions in a row, drawn like the wallet window: the transactions as rows on the left, the one it is about
// large on the right. Only HTML from the values given to it: no board, no wallet, no page access. The style guide draws it too.
import { esc } from './escape.js';

const icon = path => `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>`;
const CHECK = icon('M5 13l5 5L19 7'), ALERT = icon('M12 5v9M12 19v.01'), SPINNER = '<span class="spinner" aria-hidden="true"></span>';
// state: [word, tone, mark]
const STATES = {
  waiting: ['Waiting', 'idle', ''], checking: ['Checking', 'wait', ''], wallet: ['Approve now', 'wait', ''], sent: ['Sent', 'wait', ''],
  confirmed: ['Placed', 'good', CHECK], failed: ['Not placed', 'bad', ALERT], unknown: ['Result open', 'wait', ALERT], skipped: ['Skipped', 'bad', ALERT], unsigned: ['Not signed', 'idle', ''],
};
const STEPS = ['Check', 'Approve', 'Game confirms'];

// items: [{ id, state, icon, amount, name, place, label, costs: [{ icon, amount, name }], parts: [{ icon, name, what, place }], facts: [[name, html]]
// words, exact, art, text, txId }]; `icon`, `place`, `exact` and facts are finished HTML, everything else is plain text. `parts` are the pieces of one
// transaction, `words` replaces state words, `exact` is its folded raw data. `at` is the item on the right, `step` 0 to 3 as in outcomeHtml.
export function signingRunHtml({ items, at, title, tone, step = null, text = '', clock = '', wallet = '', busy = false, spin = busy, listLabel = 'Orders' }) {
  const item = items[at];
  const row = (entry, index) => {
    const [state, look, mark] = STATES[entry.state], word = entry.words?.[entry.state] || state;
    const tag = busy ? 'div' : 'button';
    return `<li><${tag} class="sr-row" data-order-run-item="${esc(entry.id)}"${busy ? '' : ` type="button" aria-pressed="${index === at}"`}${index === at ? ' data-current' : ''}>${entry.icon}<span><b>${esc(`${entry.amount || ''} ${entry.name}`.trim())}</b>${entry.place}</span><em data-tone="${look}">${mark}${word}</em></${tag}></li>`;
  };
  const steps = step === null ? '' : `<ol class="os-steps" aria-label="Signing steps">${STEPS.map((name, index) =>
    `<li${index < step ? ' class="is-done"' : index === step ? ' aria-current="step"' : ''}><span aria-hidden="true">${index < step ? CHECK : index + 1}</span>${name}</li>`).join('')}</ol>`;
  const costs = item.costs?.length ? `<div class="sr-costs"><h4>Uses</h4><ul>${item.costs.map(cost => `<li>${cost.icon}<span><b>${esc(cost.amount)}</b>${esc(cost.name)}</span></li>`).join('')}</ul></div>` : '';
  const parts = item.parts?.length ? `<ul class="sr-parts" aria-label="In this transaction" tabindex="0">${item.parts.map(part => `<li>${part.icon}<span><b>${esc(part.name)}</b>${esc(part.what)}</span>${part.place}</li>`).join('')}</ul>` : '';
  const facts = item.facts?.length ? `<dl class="sr-facts">${item.facts.map(([name, value]) => `<div><dt>${esc(name)}</dt><dd>${value}</dd></div>`).join('')}</dl>` : '';
  return `<section class="sr-run${items.length > 1 ? ' has-list' : ''}" data-tone="${tone}">
    ${items.length > 1 ? `<ol class="sr-list" aria-label="${esc(listLabel)}">${items.map(row).join('')}</ol>` : ''}
    <div class="sr-detail"><header class="sr-state" role="${tone === 'bad' ? 'alert' : 'status'}"><span class="sr-mark">${{ good: CHECK, bad: ALERT }[tone] || (busy || spin ? SPINNER : ALERT)}</span><div><h3>${esc(title)}</h3>${text ? `<p>${esc(text)}</p>` : ''}</div>${clock}</header>
      <div class="sr-hero${parts ? ' is-short' : ''}" data-order-run-now>${item.icon}<div><span>${esc(item.label)}</span>${item.amount ? `<b>${esc(item.amount)}</b>` : ''}<strong>${esc(item.name)}</strong></div>${facts}</div>
      ${parts}${costs}${item.exact ? `<div data-ch-key="exact-${esc(item.id)}">${item.exact}</div>` : ''}${steps}${wallet}</div></section>`;
}

// Changes never says "wallet" (maintainer, 2026-12-28): the wallet is another screen. It names what asks for the signature: Keychain or HiveAuth.
// An amount "in your wallet" is a balance and stays as it is.
export const nameTheSigner = (text, app) => String(text || '').replace(/\bWallet not connected/g, `${app} is not connected`).replace(/\bWallet signed\b/g, `${app} signed`)
  .replace(/\b((?:DEC|SPS|Crystals|more|on hand) in )?(?:your|the|a|this|a different) wallet\b/gi, (found, balance) => (balance ? found : app)).replace(/\bwallet (request|approval)/gi, `${app} $1`);

export const transactionLinkHtml = txId => (/^[a-f0-9]{40}$/i.test(txId || '')
  ? `<a class="sr-link" href="https://hivehub.dev/tx/${txId}" target="_blank" rel="noopener noreferrer">View transaction</a>` : '');
