// The bar under the header while this board is only viewed: not logged in, a login that ended, or somebody else's board.
import { loginAccount } from './login-state.js';
import { drawLoginBar, loginBarMarkup } from './login-view.js';
import { stagedPlotCount, switchPlayer } from './board.js';
import { continueLogin, openLogin } from './login-box.js';
import { walletAccount } from './wallet.js';

export const loginBarHtml = (account = walletAccount(), staged = stagedPlotCount()) => loginBarMarkup(account, staged);

let bar = null;
function renderBar() {
  if (!bar) return;
  drawLoginBar(bar, walletAccount(), stagedPlotCount());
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
  continueLogin();
}
