// The one login on the Cards page: the badge on the avatar and the view-only bar, as on the board. Both are drawn from login-state.js alone. The login box
// and the account panel (account-menu.js) reach board.js through wallet.js, so they load on the first press, as the wallet does (cards-wallet.js).
import { loginAccount } from './login-state.js';
import { drawLoginBar, drawLoginButton, pageOfPlayer } from './login-view.js';

let accountPanel = null;   // the promise of account-menu.js, once pressed
let panelMounted = false;  // from then on it draws the badge itself
function loadAccountPanel() {
  // wallet.js first: see cards-wallet.js
  accountPanel ??= import('./wallet.js').then(() => import('./account-menu.js')).then((module) => { module.mountAccountMenu({ bar: false }); panelMounted = true; });
  accountPanel.catch(() => { accountPanel = null; });   // a failed load may be pressed again
  return accountPanel;
}

export function initCardsLogin(player) {
  const button = document.getElementById('account-menu-btn'), bar = document.getElementById('login-bar');
  if (!button || !bar) return;
  let failed = false;   // the browser remembers a file that failed to load until the page is reloaded
  const draw = () => {
    if (failed) {
      bar.innerHTML = '<span><b>The login could not be loaded.</b> Check your connection, then open this page again.</span><button type="button" class="ceres-btn ceres-btn--primary" data-control-density="comfortable" data-login-bar="again">Open again</button>';
      bar.dataset.shown = ''; bar.hidden = false;
    } else drawLoginBar(bar, player());
    bar.dataset.ready = 'true';   // until now cards.html showed it by itself (data-cb-login)
    if (!panelMounted) drawLoginButton(button, player());
  };
  const press = async (pressed) => {
    pressed.setAttribute('aria-busy', 'true');
    button.dataset.tip = '';   // no hint over what is about to open
    try { await loadAccountPanel(); failed = false; } catch (_) { failed = true; return; } finally { pressed.removeAttribute('aria-busy'); draw(); }
    button.click();
  };
  button.addEventListener('click', (event) => {
    if (panelMounted) return;
    event.stopImmediatePropagation();
    if (!button.hasAttribute('aria-busy')) press(button);
  }, true);
  bar.addEventListener('click', (event) => {
    const pressed = event.target.closest('[data-login-bar]');
    if (!pressed || pressed.hasAttribute('aria-busy')) return;
    if (pressed.dataset.loginBar === 'again') location.reload();
    else if (pressed.dataset.loginBar === 'own' && loginAccount()) location.href = pageOfPlayer(loginAccount());
    else press(pressed);
  });
  window.addEventListener('ceres:login-changed', draw);
  draw();
  // Another page opened this one to log in with Keychain (login-box.js): ask now.
  let next = null;
  try { next = sessionStorage.getItem('ceres:login-next'); } catch (_) { /* blocked */ }
  if (next) loadAccountPanel().then(() => import('./login-box.js')).then((module) => { draw(); module.continueLogin(); }).catch(() => { failed = true; draw(); });
}
