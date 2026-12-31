// Nothing is staged without a login and without the production server (maintainer, 28 Dec 2026). Every staging action asks `mayStage()` first.
// Without a login the login box opens; after the login the click that was made is carried out once.
import { BOARD, CURRENT_PLAYER } from './board.js';
import { AWAY_TEXT, onChanges, stagingBlocked, waitsForLogin } from './changes-store.js';
import { loginHasEnded } from './login-state.js';
import { stageToast } from './staging.js';

const WAIT_MS = 5 * 60000;   // a click is only carried out if the login follows soon
let lastClick = null;
let waiting = null;
let restoring = 0;

const account = () => String(CURRENT_PLAYER || BOARD?.player || '').toLowerCase();
const describe = element => JSON.stringify([element.tagName, Object.entries(element.dataset || {}).sort(), element.getAttribute?.('aria-label') || '', (element.textContent || '').trim().slice(0, 80)]);

document.addEventListener('click', event => {
  const element = event.target?.closest?.('button, a, label, input, [role="button"], [role="option"], [data-asset-ref]') || event.target;
  lastClick = element?.tagName ? { element, what: describe(element), at: Date.now() } : null;
}, true);

/* * Restoring what is already saved is not staging. */
export function whileRestoring(fn) { restoring += 1; try { return fn(); } finally { restoring -= 1; } }

export function mayStage() {
  if (restoring) return true;
  const player = account();
  const blocked = stagingBlocked(player);
  if (!blocked) return true;
  if (blocked === 'login') {
    waiting = lastClick && Date.now() - lastClick.at < 5000 ? { ...lastClick, player, until: Date.now() + WAIT_MS } : null;
    import('./login-box.js').then(({ openLogin }) => openLogin({ account: player, mode: waiting ? 'stage' : '' }));
  } else {
    stageToast(blocked === 'other' ? `This is ${player}'s board. Log in as ${player} to stage changes here.` : blocked === 'away' ? AWAY_TEXT : 'Your staged changes are still loading. Try again in a moment.', true);
  }
  return false;
}

// The login ended before the last change was saved: it waits in this page, and the login is offered once.
let offered = false;
onChanges(() => {
  const player = account();
  if (!player || !waitsForLogin(player) || !loginHasEnded(player)) { offered = false; return; }
  if (offered) return;
  offered = true;
  import('./login-box.js').then(({ openLogin }) => openLogin({ account: player, mode: 'unsaved' }));
});

onChanges(() => {
  if (!waiting) return;
  if (Date.now() > waiting.until || waiting.player !== account()) { waiting = null; return; }
  if (stagingBlocked(waiting.player)) return;
  const { element, what } = waiting;
  waiting = null;
  // The login redraws parts of the page: the same control may be a new element now. If it is gone, the player clicks again.
  setTimeout(() => {
    const same = element.isConnected ? element : [...document.getElementsByTagName(element.tagName)].filter(item => describe(item) === what);
    const target = Array.isArray(same) ? (same.length === 1 ? same[0] : null) : same;
    if (target && !target.disabled) target.click();
  }, 0);
});
