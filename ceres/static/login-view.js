// What the header badge shows, for the board (account-menu.js) and for Cards (cards-login.js). It imports only login-state.js, so /cards can draw it at
// once without loading the board's modules. There is no bar about the login anywhere.
import { loginAccount, loginWallet } from './login-state.js';

export const onCardsPage = () => globalThis.location?.pathname === '/cards';
// The same page for another player. Cards keeps its view (My cards, Market, My purchases).
export function pageOfPlayer(account) {
  const mode = onCardsPage() ? document.body?.dataset.cbMode || new URLSearchParams(location.search).get('mode') : '';   // the view buttons do not write the address
  return `${location.pathname}?player=${encodeURIComponent(account)}${mode ? `&mode=${encodeURIComponent(mode)}` : ''}`;
}

// `shown` = the player this page shows; `open` = the account panel is open.
export function drawLoginButton(button, shown, open = false) {
  const account = loginAccount();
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
