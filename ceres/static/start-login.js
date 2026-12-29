// The start page's login. The form in start.html works at once (it opens any board for viewing); the wallet part loads right behind it, and a wallet
// button pressed before that is carried out as soon as it is there.
import './refresh-reset.js';   // first: login-box.js loads the signing modules, and none may read a hanging transaction before this ran
import { goTo, loginArriving, loginSettled, pageOnlyLogin } from './login-state.js';

const form = document.getElementById('start-form');
if (window.matchMedia?.('(hover: none) and (pointer: coarse)').matches) {   // the names login-box.js uses on a phone, from the first moment
  for (const [name, label] of [['keychain', 'Keychain app'], ['hiveauth', 'QR code']]) form.querySelector(`[data-login="${name}"]`).lastChild.data = label;
}
let early = '';
const remember = event => { const button = event.target.closest('[data-login]'); if (button) early = button.dataset.login; };
form.addEventListener('click', remember);
// "View only" of another board, or Enter: a Keychain login goes along, which a plain form cannot do.
form.addEventListener('submit', event => {
  const name = form.querySelector('.login-name')?.value.trim().toLowerCase();
  if (!name || !(pageOnlyLogin() || loginArriving())) return;
  event.preventDefault();
  goTo(`/?player=${encodeURIComponent(name)}`);
});
import('./login-box.js').then(async ({ mountStartLogin, startLogin }) => {
  if (loginArriving()) await loginSettled();   // the logo on the board leads here with the login: then the box says whose board to open
  form.removeEventListener('click', remember);
  mountStartLogin(form, form.querySelector('.login-name')?.value || '');
  if (early) startLogin(early);
});
