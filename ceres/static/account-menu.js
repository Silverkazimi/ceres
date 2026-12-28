// The account badge on the player's avatar and its panel (maintainer, 28 Dec 2026): who is logged in, until when, switch account, log out, saved data. Logging in itself is login-box.js.
import { esc } from './escape.js';
import { deleteSaved, disconnect } from './account-space.js';
import { LOGIN_NOTES, openLogin } from './login-box.js';
import { mountLoginBar } from './login-bar.js';
import { switchPlayer } from './board.js';
import { hasLogin, loginAccount, loginExpires, loginWallet } from './login-state.js';
import { stageToast } from './staging.js';
import { accountWalletRequest, setLoginTarget, walletAccount, walletBusy, walletLogoHtml } from './wallet.js';

const state = { open: false, busy: false, note: '', confirm: null, done: '', manage: false };
let button = null;
let panel = null;

const act = (name, label, extra = '') => `<button type="button" class="ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-account="${name}"${extra}>${label}</button>`;
const danger = ' data-control-case="destructive"';
const ICONS = {
  home: '<path d="M4 11l8-7 8 7M6 10v10h12V10"/>', switch: '<path d="M4 8h15l-4-4M20 16H5l4 4"/>', out: '<path d="M10 4H5v16h5M9 12h11l-4-4M20 12l-4 4"/>',
  devices: '<path d="M3 5h13v9H3zM6 18h7M18 9h3v10h-5v-3"/>', data: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>', info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7v.5"/>', more: '<path d="M6 9l6 6 6-6"/>',
};
const icon = name => `<svg class="acct-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${ICONS[name]}</svg>`;
const row = (name, picture, label, extra = '') => `<button type="button" class="acct-row ceres-btn ceres-btn--secondary" data-control-density="comfortable" data-account="${name}"${extra}>${icon(picture)}<span>${label}</span></button>`;

export function accountMenuHtml(account = loginAccount()) {
  if (!account) return '';
  const kind = loginWallet(account), ends = loginExpires(account);
  const until = ends?.expires ? `Until ${new Date(ends.expires).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })}` : '';
  const off = state.busy ? ' disabled' : '';
  const confirmText = {
    space: 'This permanently deletes your saved routing setup, staged changes and their older versions from the Ceres server, and logs you out on every device. Copies on your own devices stay. Your wallet will ask you to sign a short message.',
    cache: 'This deletes the game data Ceres cached for this account. It is fetched again the next time you open the board. Your saved setup stays. Your wallet will ask you to sign a short message.',
  }[state.confirm];
  const request = state.busy && state.confirm && kind === 'hiveauth' ? accountWalletRequest(account) : null;
  const head = `<div class="acct-head">${walletLogoHtml(kind || 'keychain')}<div><p class="acct-name">${esc(account)}</p><p class="acct-note acct-state" role="status">Logged in${kind ? ` with ${kind === 'keychain' ? 'Keychain' : 'HiveAuth'}` : ''}</p>${until ? `<p class="acct-note acct-until" data-tip="${esc(until)}" data-tip-body="Every visit adds time, up to 90 days in total.">${esc(until)}</p>` : ''}</div></div>`;
  const notes = `${state.note ? `<p class="acct-note acct-warn" role="alert">${esc(state.note)}</p>` : ''}${state.done ? `<p class="acct-note acct-state" role="status">${esc(state.done)}</p>` : ''}`;
  if (confirmText) {   // one question at a time: the other rows are away until it is answered
    return `${head}<p class="acct-note acct-warn" role="alert">${confirmText}</p>${state.busy ? (request?.link ? `<div class="login-qr" role="img" aria-label="HiveAuth QR code">${request.svg}</div>` : `<p class="login-wait" role="status"><span class="spinner" aria-hidden="true"></span><span>Approve in ${kind === 'hiveauth' ? 'the Keychain app' : 'the Keychain window'}</span></p>`) : ''}${notes}<div class="acct-actions">${act('delete-confirm', 'Delete now', danger + off)}${act('delete-cancel', 'Cancel', off)}</div>`;
  }
  const board = walletAccount();
  const more = state.manage
    ? `${row('signout-all', 'devices', 'Log out on all devices', off)}${row('delete-space', 'data', 'Delete saved data…', danger + off)}${row('delete-cache', 'data', 'Delete cached data…', danger + off)}<a class="acct-row ceres-btn ceres-btn--secondary" data-control-density="comfortable" href="/static/privacy.html" target="_blank" rel="noopener">${icon('info')}<span>Privacy</span></a>` : '';
  return `${head}${notes}<div class="acct-rows">${board && board !== account ? row('own', 'home', 'Open my board', off) : ''}${row('switch', 'switch', 'Switch account', off)}${row('signout', 'out', 'Log out', off)}</div>
    <div class="acct-rows acct-more">${row('manage', 'more', 'More options', ` aria-expanded="${state.manage}"${off}`)}${more}</div>`;
}

function place() {
  if (!panel || !button) return;
  const box = button.getBoundingClientRect();
  panel.style.insetBlockStart = `${Math.round(box.bottom + 6)}px`;
  const left = Math.max(8, Math.round(Math.min(box.left + box.width / 2 - panel.offsetWidth + 28, window.innerWidth - panel.offsetWidth - 8)));
  panel.style.insetInlineStart = `${left}px`;
  panel.style.setProperty('--acct-arrow-x', `${Math.round(box.left + box.width / 2 - left)}px`);
}

function render() {
  if (!panel) return;
  const account = loginAccount();
  if (!account) state.open = false;
  panel.hidden = !state.open;
  if (button) {
    button.setAttribute('aria-expanded', String(state.open));
    button.classList.add('has-label');
    button.classList.toggle('is-signed-in', Boolean(account));
    const field = button.closest?.('.player-switch');   // the ring around the avatar: my board, somebody else's, or not logged in
    if (field) field.dataset.login = !account ? 'none' : hasLogin(walletAccount()) ? 'own' : 'other';
    const html = account ? `${walletLogoHtml(loginWallet(account) || 'keychain')}<span>Logged in</span>` : '<span>Log in</span>';
    if (button.dataset.shown !== html) { button.innerHTML = html; button.dataset.shown = html; }
    button.setAttribute('aria-label', account ? `Account: logged in as ${account}` : 'Log in');
    if (state.open) button.dataset.tip = '';
    else { button.dataset.tip = account ? `Logged in as ${account}` : 'Log in'; button.dataset.tipBody = account ? 'Switch account, log out or see what is saved.' : 'You can look at everything without a login. Log in to save or sign.'; }
  }
  if (!state.open) return;
  const focused = panel.contains?.(document.activeElement) ? document.activeElement.dataset?.account : '';
  panel.style.minBlockSize = state.confirm ? `${panel.offsetHeight}px` : '';   // never shrinks away under the pointer while it asks: the board's hints would cover the question
  panel.innerHTML = accountMenuHtml();
  place();
  if (focused) (panel.querySelector(`[data-account="${focused}"]`) || panel.querySelector('[data-account="delete-cancel"], [data-account]'))?.focus({ preventScroll: true });
}

function close() { if (state.open) { state.open = false; render(); button?.focus?.({ preventScroll: true }); } }

async function deleteNow() {
  const account = loginAccount(), scope = state.confirm;
  if (!account || !scope || state.busy) return;
  if (walletBusy()) { state.note = 'Finish the open wallet request first.'; render(); return; }
  state.busy = true; state.note = ''; state.done = ''; render();
  setLoginTarget(account, loginWallet(account));
  const result = await deleteSaved(account, scope);
  setLoginTarget('');
  state.busy = false;
  if (result.ok) {
    state.confirm = null;
    const done = scope === 'space'
      ? `Deleted ${result.documents} saved file${result.documents === 1 ? '' : 's'} from the server.${result.kept_safety_records ? ' A routing transaction with an unknown result is still remembered, so it cannot be signed twice.' : ''}`
      : `Deleted ${result.files} cached file${result.files === 1 ? '' : 's'}.`;
    if (scope === 'space') stageToast(`${done} You are logged out on every device.`);   // the panel closes with the login
    else state.done = done;
    window.dispatchEvent(new CustomEvent('ceres:space-changed', { detail: { account } }));
  } else state.note = result.reason === 'declined' ? 'You refused it in your wallet. Nothing was deleted.' : LOGIN_NOTES[result.reason] || 'This did not work. Nothing was deleted. Try again in a minute.';
  render();
}

async function signOutNow(everywhere) {
  const account = loginAccount();
  if (!account || state.busy) return;
  state.note = ''; state.done = ''; state.busy = true; render();
  const result = await disconnect(account, { everywhere });
  state.busy = false;
  if (result.reason === 'ended') stageToast('This login had already ended, so your other devices are still logged in. Log in again, then choose "Log out on all devices".', true);
  else if (result.reason === 'switched') stageToast(`This browser is now logged in as ${loginAccount()}. Nobody was logged out.`, true);
  else if (!result.ok) state.note = 'The server did not answer. You are still logged in. Try again.';
  render();
}

export function mountAccountMenu() {
  mountLoginBar();
  button = document.getElementById('account-menu-btn');
  if (!button || panel) return;
  panel = document.createElement('div');
  panel.id = 'account-menu'; panel.className = 'account-menu'; panel.setAttribute('role', 'group'); panel.setAttribute('aria-label', 'Account'); panel.hidden = true;
  document.body.appendChild(panel);
  button.addEventListener('click', (event) => {
    event.stopPropagation();
    if (!loginAccount()) { openLogin(); return; }
    state.open = !state.open; state.note = ''; state.done = '';
    if (!state.busy) { state.manage = false; state.confirm = null; }
    render();
  });
  panel.addEventListener('click', (event) => {
    event.stopPropagation();   // rerendering detaches the clicked node before the document outside-click listener runs.
    const action = event.target.closest('[data-account]');
    if (!action || action.disabled || event.detail > 1) return;   // the second half of a double click would hit whatever the redraw put there
    const name = action.dataset.account;
    if (name === 'own') { state.open = false; render(); switchPlayer(loginAccount()); }
    else if (name === 'switch') { state.open = false; render(); openLogin({ mode: 'switch' }); }
    else if (name === 'signout' || name === 'signout-all') signOutNow(name === 'signout-all');
    else if (name === 'manage') { state.manage = !state.manage; state.confirm = null; render(); }
    else if (name === 'delete-space' || name === 'delete-cache') { state.confirm = name.slice(7); state.note = ''; state.done = ''; render(); }
    else if (name === 'delete-cancel') { state.confirm = null; render(); }
    else if (name === 'delete-confirm') deleteNow();
  });
  document.addEventListener('click', (event) => { if (state.open && !panel.contains(event.target) && !button.contains(event.target)) close(); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && state.open && !event.defaultPrevented) { event.preventDefault(); close(); } });
  for (const type of ['ceres:login-changed', 'ceres:wallet-changed', 'ceres:space-changed', 'ceres:player-changed']) window.addEventListener(type, render);
  window.addEventListener('resize', place);
  render();
}
