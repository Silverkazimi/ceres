// The one login on the Cards page: the badge on the avatar, as on the board, drawn from login-state.js alone. The login box
// and the account panel (account-menu.js) reach board.js through wallet.js, so they run on the first press, as the wallet does (cards-wallet.js). Their files
// are fetched quietly once the cards are shown, so that press does not wait for the network.
import { drawLoginButton } from './login-view.js';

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
  accountPanel ??= import('./wallet.js').then(() => import('./account-menu.js')).then((module) => { module.mountAccountMenu(); panelMounted = true; });
  accountPanel.catch(() => { accountPanel = null; });   // a failed load may be pressed again
  return accountPanel;
}

export function initCardsLogin(player) {
  const button = document.getElementById('account-menu-btn');
  if (!button) return;
  let failed = false;   // the browser remembers a file that failed to load until the page is reloaded
  const draw = () => {
    if (failed) {   // said on the button itself: the next press opens the page again
      button.classList.remove('is-signed-in');
      button.innerHTML = '<span>Open again</span>'; button.dataset.shown = '';
      button.dataset.tip = 'The login could not be loaded'; button.dataset.tipBody = 'Check your connection, then press here to open this page again.';
      button.setAttribute('aria-label', 'The login could not be loaded. Open this page again');
    } else if (!panelMounted) drawLoginButton(button, player());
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
    if (failed) location.reload();
    else if (!button.hasAttribute('aria-busy')) press(button);
  }, true);
  window.addEventListener('ceres:login-changed', draw);
  for (const type of ['pointerenter', 'focus']) button.addEventListener(type, fetchLoginFiles, { once: true });
  draw();
  fetchLoginFilesWhenQuiet();
}
