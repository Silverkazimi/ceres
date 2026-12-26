// cards-wallet.js -- : the board's wallet on the Cards page.
// The same wallet, not a copy: regional-dec.js (the board's wallet drawer, its tabs, swap / transfer / pool / DEC stake cards
// signing through wallet.js and broadcast-gate.js) is loaded on the first press of a wallet control and mounted with its own
// initRegionalDec(), exactly as on the board. Its module graph reaches board.js (wallet.js reads the page's player from it)
// on this page that player is the URL's ?player=, which card-browser.js always writes, so the wallet is the shown player's.
// The graph is loaded on demand, as the checkout (card-checkout.js) already loads it, so opening /cards still never loads the
// board's modules. This file imports nothing.
// It opens from the wallet button in the page header, on every screen size.
// the
// wallet stack sits above the Cards dialogs (card-browser.css), and the checkout re-reads its quote when the wallet closes.

let mounted = null;

// The wallet module, loaded once; every wallet control waits for the same promise.
export function mountWallet() {
  if (!mounted) {
    // wallet.js first, as card-checkout.js enters the graph: wallet.js -> board.js evaluates board.js completely before wallet.js
    // reads the page's player at load. Entering through regional-dec.js would reach wallet.js inside board.js's own import
    // cycle, before board.js has its player (a "before initialization" error).
    mounted = import('./wallet.js').then(() => import('./regional-dec.js')).then((module) => {
      module.initRegionalDec();
      document.body.dataset.cardsWallet = 'ready';
      return module;
    });
    mounted.catch(() => { mounted = null; });
  }
  return mounted;
}

// First press: load and mount the wallet, then hand the same press to the wallet's own control.
function firstPress(button) {
  if (!button) return;
  const onFirst = async (event) => {
    if (document.body.dataset.cardsWallet === 'ready') return;
    event.preventDefault();
    event.stopImmediatePropagation();
    button.removeEventListener('click', onFirst, true);
    button.setAttribute('aria-busy', 'true');
    try { await mountWallet(); } catch (_) { button.addEventListener('click', onFirst, true); return; } finally { button.removeAttribute('aria-busy'); }
    button.click();
  };
  button.addEventListener('click', onFirst, true);
}

export function initCardsWallet() {
  firstPress(document.getElementById('regional-dec-button'));
}
