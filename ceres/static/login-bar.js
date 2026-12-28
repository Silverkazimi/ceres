// The bar under the header while this board is only viewed: not logged in, a login that ended, or somebody else's board.
import { esc } from './escape.js';
import { hasLogin, loginAccount, loginHasEnded } from './login-state.js';
import { stagedPlotCount, switchPlayer } from './board.js';
import { openLogin } from './login-box.js';
import { walletAccount } from './wallet.js';

const btn = (action, label) => `<button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-login-bar="${action}">${label}</button>`;
export function loginBarHtml(account = walletAccount(), staged = stagedPlotCount()) {
  if (!account || hasLogin(account)) return '';
  const own = loginAccount();
  if (own) return `<span><b>View only.</b> This is the board of ${esc(account)}. You are logged in as ${esc(own)}.</span>${btn('own', 'Open my board')}`;
  if (loginHasEnded(account)) {
    const kept = staged ? ` Your staged changes on ${staged} plot${staged === 1 ? '' : 's'} are kept. Log in to save or sign them.` : ' Log in to save or sign.';
    return `<span><b>Your login has ended.</b>${kept}</span>${btn('login', 'Log in')}`;
  }
  return `<span><b>View only.</b> You can look at everything. Log in to save or sign.</span>${btn('login', 'Log in')}`;
}

let bar = null;
function renderBar() {
  if (!bar) return;
  const html = loginBarHtml();
  if (bar.dataset.shown !== html) { bar.innerHTML = html; bar.dataset.shown = html; }
  bar.hidden = !html;
  bar.classList.toggle('is-ended', loginHasEnded(walletAccount()));
}
export function mountLoginBar() {
  const header = document.querySelector('header.board-header');
  if (!header || bar) return;
  bar = document.createElement('div');
  bar.id = 'login-bar'; bar.className = 'login-bar'; bar.setAttribute('role', 'status'); bar.hidden = true;
  header.insertAdjacentElement('afterend', bar);
  bar.addEventListener('click', (event) => {
    const action = event.target.closest('[data-login-bar]')?.dataset.loginBar;
    if (action === 'login') openLogin();
    else if (action === 'own' && loginAccount()) switchPlayer(loginAccount());
  });
  for (const type of ['ceres:login-changed', 'ceres:wallet-changed', 'ceres:player-changed']) window.addEventListener(type, renderBar);
  renderBar();
}
