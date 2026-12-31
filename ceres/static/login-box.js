// The one login box of Ceres (maintainer, 28 Dec 2026: one name field, the two wallets side by side, each button logs in directly). The start page shows it in
// the page; everywhere else openLogin() shows it in a dialog over the board. One approval connects the wallet AND logs in; nothing is sent to Hive.
import { esc } from './escape.js';
// wallet.js before board.js: wallet.js reads the page's player while it loads, so board.js must be complete by then (see cards-wallet.js).
import { accountWalletRequest, cancelAccountWalletRequest, keychainAvailable, pairAccountWalletAgain, setLoginTarget, walletAccount, walletBusy, walletLogoHtml, walletScanHintHtml } from './wallet.js';
import { CURRENT_PLAYER, switchPlayer } from './board.js';
import { hasLogin, loginAccount, loginEndedOnTime, loginHasEnded } from './login-state.js';
import { connect } from './account-space.js';
import { pageOfPlayer } from './login-view.js';

const KEYCHAIN_WAIT_MS = 120000;
const NAME = /^[a-z][a-z0-9.-]{2,15}$/;
export const LOGIN_NOTES = {
  declined: 'You refused the login in your wallet. Nothing was changed. You can try again.',
  'no-answer': 'No answer from your wallet in time. You are not logged in. You can try again.',
  wallet: 'Your wallet could not approve this login. Check that this account is in your wallet, then try again.',
  refused: 'The approval does not match this account. Nothing was changed.',
  busy: 'Too many attempts. Try again in a minute.',
  unavailable: 'The login cannot be checked right now. You can still view every board. Try again in a minute.',
};
const box = { host: null, mode: 'start', name: '', running: null, note: '', attempt: 0 };
let clock = null;

const onPhone = () => Boolean(window.matchMedia?.('(hover: none) and (pointer: coarse)').matches);
const cleanName = value => String(value || '').trim().replace(/^@/, '').toLowerCase();
const btn = (action, label, kind = 'secondary', extra = '') => `<button type="button" class="ceres-btn ceres-btn--${kind}" data-control-density="comfortable" data-login="${action}"${extra}>${label}</button>`;

export function loginFormHtml({ name = '', note = '', phone = onPhone() } = {}) {
  return `${note ? `<p class="login-note" role="alert">${esc(note)}</p>` : ''}
    <input type="text" class="ceres-wide-input login-name" data-control-density="comfortable" name="player" value="${esc(name)}" placeholder="Account name" autocomplete="username" autocapitalize="none" spellcheck="false" aria-label="Account name" required>
    <p class="login-with">Log in with</p>
    <div class="login-wallets" role="group" aria-label="Log in with">${btn('keychain', `${walletLogoHtml('keychain')}${phone ? 'Keychain app' : 'Keychain'}`, 'primary')}${btn('hiveauth', `${walletLogoHtml('hiveauth')}${phone ? 'QR code' : 'HiveAuth'}`, 'primary')}</div>
    <p class="login-small">One approval in your wallet. No transaction, no cost. You stay logged in: with Keychain for 2 days, with HiveAuth for the time you allow in the app.</p>`;
}

const leftText = until => { const left = Math.max(0, Math.ceil((until - Date.now()) / 1000)); return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`; };
// Waiting for the wallet: `run` = { account, kind, app }, `request` = what HiveAuth currently shows (wallet.js).
export function loginWaitHtml(run, request = null) {
  const who = `<b>${esc(run.account)}</b>`;
  const wait = text => `<p class="login-wait" role="status"><span class="spinner" aria-hidden="true"></span><span>${text}</span></p>`;
  const time = request?.until ? `<p class="login-small">Waits for another <span data-login-until="${Number(request.until)}">${leftText(request.until)}</span></p>` : '';
  if (run.kind === 'keychain') {
    return `${wait('Confirm in the Keychain window')}<p class="login-text">Logging in as ${who}. Approve the message there.</p><p class="login-small">No window? Click the Keychain icon at the top right of your browser.</p>${btn('stop', 'Back')}`;
  }
  if (request?.action === 'challenge') {   // the phone is still connected: it only has to approve the login text
    return `${wait('Approve in the Keychain app')}<p class="login-text">Open the Keychain app on your phone and approve the login for ${who}.</p>${time}${btn('pair-again', 'Show a QR code instead')}${btn('stop', 'Stop waiting')}`;
  }
  if (!request?.link) return `${wait('Preparing the login…')}${btn('stop', 'Stop waiting')}`;
  const again = request.again ? `<p class="login-note" role="alert"><b>Almost there.</b> Not connected yet: the Keychain app refused, usually because it was still locked. Keep it open and unlocked, then ${run.app ? 'press the button again' : 'scan this new code'}.</p>` : '';
  if (run.app) {
    return `${again}${wait('Approve in the Keychain app')}<p class="login-text">Logging in as ${who}. Unlock the app first, approve there, then come back to this page.</p>
      <a class="ceres-btn ceres-btn--primary" data-control-density="comfortable" href="${esc(request.link)}" rel="noreferrer">${walletLogoHtml('keychain')}Open Keychain app</a>${btn('show-qr', 'Show a QR code instead')}${time}${btn('stop', 'Stop waiting')}`;
  }
  // The unlock step stands above the code: a locked Keychain app that a scan opens refuses the login (library/hiveauth.md, "Refused pairing").
  return `${again || walletScanHintHtml()}${wait(again ? 'Scan the new code' : 'Then scan this code')}<div class="login-qr" role="img" aria-label="HiveAuth QR code">${request.svg}</div>
    <p class="login-text">Approve the login for ${who} in the app.</p>${time}${btn('stop', 'Stop waiting')}`;
}

function introHtml() {
  const account = loginAccount();
  if (box.mode === 'start') {
    return account && !box.running ? `<a class="ceres-btn ceres-btn--primary login-continue" data-control-density="comfortable" href="/?player=${encodeURIComponent(account)}">Open the board of ${esc(account)}</a><p class="login-small">You are logged in as <b>${esc(account)}</b>. Another account:</p>` : '';
  }
  const ended = !account && loginHasEnded(walletAccount());
  const title = box.mode === 'switch' ? 'Switch account' : ended ? 'Log in again' : 'Log in';
  const text = account && box.mode === 'reconnect' ? 'Your wallet is not connected any more. One approval connects it again.'
    : account ? `You are logged in as <b>${esc(account)}</b>. This stays so until the other account is approved. Staged changes of ${esc(account)} are kept for ${esc(account)}.`
    : box.mode === 'stage' ? 'Staged changes are saved to your account. After the login, your click is carried out.'
    : box.mode === 'unsaved' ? 'Your last change is not saved yet. Log in again and Ceres saves it.'
    : `${ended ? `${loginEndedOnTime(walletAccount()) ? 'Your login has run out.' : 'Your login was ended early, for example by “Log out on all devices”.'} ` : ''}Everything you staged stays where it is.`;
  return `<div class="login-head"><h2 id="login-title">${title}</h2>${btn('close', 'Close')}</div><p class="login-text">${text}</p>`;
}

function render() {
  if (!box.host) return;
  const active = box.host.contains?.(document.activeElement) ? document.activeElement : null, typing = active?.classList?.contains('login-name');
  const caret = typing ? [active.selectionStart, active.selectionEnd] : null, pressed = active?.dataset?.login || '';
  const run = box.running;
  box.host.innerHTML = `${introHtml()}${run ? loginWaitHtml(run, run.kind === 'hiveauth' ? accountWalletRequest(run.account) : null) : loginFormHtml({ name: box.name, note: box.note })}`;
  if (typing) {   // the cursor stays where the player types
    const field = box.host.querySelector('.login-name');
    field?.focus();
    if (field && caret[0] != null) field.setSelectionRange?.(caret[0], caret[1]);
  } else if (pressed) box.host.querySelector(`[data-login="${pressed}"]`)?.focus();
  clearInterval(clock);
  clock = run ? setInterval(() => { for (const el of box.host?.querySelectorAll('[data-login-until]') || []) el.textContent = leftText(Number(el.dataset.loginUntil)); }, 1000) : null;
}

function stop(note = '') {
  const run = box.running;
  if (!run) return;
  ++box.attempt;
  box.running = null;
  clearTimeout(run.timer);
  cancelAccountWalletRequest(run.account);
  setLoginTarget('');
  box.note = note;
  render();
}

export async function startLogin(button) {
  const account = cleanName(box.host?.querySelector('.login-name')?.value ?? box.name);
  box.name = account;
  if (box.running) return;
  const phone = onPhone();
  // On a phone the Keychain app is reached through HiveAuth, unless this page is open inside the Keychain app itself.
  const kind = button === 'keychain' && (!phone || keychainAvailable()) ? 'keychain' : 'hiveauth';
  box.note = !NAME.test(account) ? 'Type your account name first.'
    : walletBusy() ? 'Finish the open wallet request first. Then log in.'
    : kind === 'keychain' && !keychainAvailable() ? 'The Hive Keychain extension was not found in this browser. Use HiveAuth with the Keychain app on your phone.'
    : kind === 'hiveauth' && !window.isSecureContext ? 'HiveAuth needs a secure (https) page.' : '';
  if (box.note) { render(); if (!NAME.test(account)) box.host.querySelector('.login-name')?.focus(); return; }
  const attempt = ++box.attempt;
  const run = box.running = { account, kind, app: button === 'keychain' && kind === 'hiveauth', timer: null };
  if (kind === 'keychain') run.timer = setTimeout(() => { if (box.attempt === attempt) stop(LOGIN_NOTES['no-answer']); }, KEYCHAIN_WAIT_MS);
  setLoginTarget(account, kind);
  render();
  const result = await connect(account, { shouldContinue: () => box.attempt === attempt, wallet: kind, renew: true });
  if (box.attempt !== attempt) return;
  clearTimeout(run.timer);
  box.running = null;
  setLoginTarget('');
  if (!result.ok) { box.note = LOGIN_NOTES[result.reason] || LOGIN_NOTES.unavailable; render(); return; }
  box.note = '';
  finish(account);
}

function finish(account) {
  if (box.mode === 'start') { location.href = `/?player=${encodeURIComponent(account)}`; return; }
  closeLogin();
  if (account === walletAccount()) return;
  if (CURRENT_PLAYER && location.pathname === '/') { switchPlayer(account); return; }
  location.href = pageOfPlayer(account);
}

function handle(event) {
  const target = event.target.closest?.('[data-login]');
  if (!target) return;
  event.stopPropagation();
  const action = target.dataset.login;
  if (action === 'keychain' || action === 'hiveauth') startLogin(action);
  else if (action === 'stop') stop();
  else if (action === 'close') closeLogin();
  else if (action === 'pair-again') pairAccountWalletAgain(box.running?.account);
  else if (action === 'show-qr' && box.running) { box.running.app = false; render(); }
}
function attach(host, mode, name) {
  box.host = host; box.mode = mode; box.name = name; box.note = '';
  host.addEventListener('click', handle);
  host.addEventListener('input', event => { if (event.target.classList.contains('login-name')) box.name = event.target.value; });
  render();
}

// The start page: the box stands in the page, in the form whose submit opens a board for viewing.
export function mountStartLogin(form, name = '') { attach(form, 'start', name); }

let dialog = null;
export function openLogin({ account = walletAccount(), mode = '' } = {}) {
  if (dialog) return;
  dialog = document.createElement('dialog');
  dialog.className = 'login-dialog';
  dialog.setAttribute('aria-labelledby', 'login-title');
  const host = document.createElement('div');
  host.className = 'login-box';
  dialog.appendChild(host);
  document.body.appendChild(dialog);
  // The windows below listen for Escape and outside clicks on the document: what happens in this dialog is not theirs.
  for (const type of ['keydown', 'click', 'pointerdown', 'mousedown']) dialog.addEventListener(type, event => event.stopPropagation());
  dialog.addEventListener('cancel', event => { event.preventDefault(); closeLogin(); });
  dialog.addEventListener('keydown', event => {
    if (event.key === 'Enter' && event.target.classList?.contains('login-name')) { event.preventDefault(); host.querySelector('[data-login="keychain"]')?.focus(); }
  });
  attach(host, mode || (hasLogin(account) ? 'reconnect' : 'login'), mode === 'switch' ? '' : cleanName(account));
  dialog.showModal();
  (box.name ? host.querySelector('[data-login="keychain"]') : host.querySelector('.login-name'))?.focus();
}
export function closeLogin() {
  if (!dialog) return;
  const old = dialog;
  dialog = null;
  stop();
  box.host = null;
  clearInterval(clock);
  old.close();
  old.remove();
}

window.addEventListener('ceres:wallet-changed', () => { if (box.running) render(); });
window.addEventListener('ceres:login-changed', () => { if (box.host && !box.running) render(); });   // the server's answer, or another tab: who is logged in is said right
