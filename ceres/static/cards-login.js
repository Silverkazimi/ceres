// The one login on the Cards page: the badge on the avatar and the view-only bar, as on the board. Both are drawn from login-state.js alone. The login box
// and the account panel (account-menu.js) reach board.js through wallet.js, so they run on the first press, as the wallet does (cards-wallet.js). Their files
// are fetched quietly once the cards are shown, so that press does not wait for the network.
import { loginAccount } from './login-state.js';
import { drawLoginBar, drawLoginButton, pageOfPlayer } from './login-view.js';

// Into the browser's cache only: nothing runs, and a file that fails here is simply loaded by the press.
let filesFetched = false;
async function fetchLoginFiles() {
  if (filesFetched) return;
  filesFetched = true;
  try {
    const { LOGIN_FILES } = await import('./cards-login-files.js');
    const map = JSON.parse(document.querySelector('script[type="importmap"]')?.textContent || '{}').imports || {};   // the exact addresses the modules load from
    const waiting = LOGIN_FILES.map((name) => map[`/static/${name}`] || `/static/${name}`);
    const next = async () => { while (waiting.length) await fetch(waiting.shift(), { priority: 'low' }).then((answer) => answer.arrayBuffer()).catch(() => {}); };
    for (let started = 0; started < 6; started += 1) next();   // six at a time
  } catch (_) { /* the press loads them */ }
}
function fetchLoginFilesWhenQuiet() {
  if (navigator.connection?.saveData) return;
  const idle = () => (window.requestIdleCallback ? requestIdleCallback(fetchLoginFiles, { timeout: 3000 }) : setTimeout(fetchLoginFiles, 500));
  if (document.body.dataset.viewReady === 'true') { idle(); return; }
  const seen = new MutationObserver(() => { if (document.body.dataset.viewReady === 'true') { seen.disconnect(); idle(); } });
  seen.observe(document.body, { attributes: true, attributeFilter: ['data-view-ready'] });
}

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
    pressed.setAttribute('aria-busy', 'true');   // login.css shows the spinner on it after a moment; words and size stay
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
  for (const type of ['pointerenter', 'focus']) button.addEventListener(type, fetchLoginFiles, { once: true });
  draw();
  // Another page opened this one to log in with Keychain (login-box.js): ask now.
  let next = null;
  try { next = sessionStorage.getItem('ceres:login-next'); } catch (_) { /* blocked */ }
  if (next) button.setAttribute('aria-busy', 'true');   // the spinner says that something is coming
  if (next) loadAccountPanel().then(() => import('./login-box.js')).then((module) => { draw(); return module.continueLogin().catch(() => {}); }, () => { failed = true; draw(); }).finally(() => button.removeAttribute('aria-busy'));
  fetchLoginFilesWhenQuiet();
}
