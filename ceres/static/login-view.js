// What the header badge and the view-only bar show, for the board (account-menu.js, login-bar.js) and for Cards (cards-login.js). It imports only small
// modules without a graph of their own, so /cards can draw both at once without loading the board's modules.
import { esc } from './escape.js';
import { hasLogin, loginAccount, loginArriving, loginHasEnded, loginWallet } from './login-state.js';

export const onCardsPage = () => globalThis.location?.pathname === '/cards';
// The same page for another player. Cards keeps its view (My cards, Market, My purchases).
export function pageOfPlayer(account) {
  const mode = onCardsPage() ? document.body?.dataset.cbMode || new URLSearchParams(location.search).get('mode') : '';   // the view buttons do not write the address
  return `${location.pathname}?player=${encodeURIComponent(account)}${mode ? `&mode=${encodeURIComponent(mode)}` : ''}`;
}

const loginBarButton = (action, label) => `<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-login-bar="${action}">${label}</button>`;
export function loginBarMarkup(account, staged = 0) {
  if (!account || hasLogin(account) || loginArriving() === account) return '';
  const own = loginAccount() || loginArriving(), cards = onCardsPage(), use = cards ? 'buy' : 'save';
  if (own) return `<span><b>View only.</b> ${cards ? 'These are the cards' : 'This is the board'} of ${esc(account)}. You are logged in as ${esc(own)}.</span>${loginBarButton('own', cards ? 'Open my cards' : 'Open my board')}`;
  if (loginHasEnded(account)) {
    const kept = staged ? ` Your staged changes on ${staged} plot${staged === 1 ? '' : 's'} are kept. Log in to save or sign them.` : ` Log in to ${use} or sign.`;
    return `<span><b>Your login has ended.</b>${kept}</span>${loginBarButton('login', 'Log in')}`;
  }
  return `<span><b>View only.</b> You can look at everything. Log in to ${use} or sign.</span>${loginBarButton('login', 'Log in')}`;
}
export function drawLoginBar(bar, account, staged = 0) {
  const html = loginBarMarkup(account, staged);
  if (bar.dataset.shown !== html) { bar.innerHTML = html; bar.dataset.shown = html; }
  bar.hidden = !html;
  bar.classList.toggle('is-ended', loginHasEnded(account));
}

// `shown` = the player this page shows; `open` = the account panel is open.
export function drawLoginButton(button, shown, open = false) {
  const account = loginAccount() || loginArriving();
  button.setAttribute('aria-expanded', String(open));
  button.classList.add('has-label');
  button.classList.toggle('is-signed-in', Boolean(account));
  const field = button.closest?.('.player-switch');   // the ring around the avatar: my board, somebody else's, or not logged in
  if (field) field.dataset.login = !account ? 'none' : account === String(shown || '').toLowerCase() ? 'own' : 'other';
  const html = account ? `<img class="wallet-logo" src="/static/vendor/wallet/${loginWallet(account) || 'keychain'}.svg" alt="" aria-hidden="true"><span>Logged in</span>` : '<span>Log in</span>';
  if (button.dataset.shown !== html) { button.innerHTML = html; button.dataset.shown = html; }
  button.setAttribute('aria-label', account ? `Account: logged in as ${account}` : 'Log in');
  if (open) button.dataset.tip = '';
  else { button.dataset.tip = account ? `Logged in as ${account}` : 'Log in'; button.dataset.tipBody = account ? 'Switch account, log out or see what is saved.' : `You can look at everything without a login. Log in to ${onCardsPage() ? 'buy' : 'save'} or sign.`; }
}
