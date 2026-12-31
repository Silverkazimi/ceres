""" (audit A09/A10): a staged plot-lock plan is removed only by the player's Undo or by the chain's own proof."""
from pathlib import Path

from tests.ceres.vm_context import run_in_module_context

PLOT_LOCK = Path(__file__).resolve().parents[2] / "ceres" / "static" / "plot-lock.js"


def test_unknown_facts_and_another_devices_plans_survive():
    run_in_module_context(r"""
(async () => {
const good = { deed_uid: 'I-1-aaaaaaaa', action: 'lock', baselineDays: null, baselineUnlockDate: null, lockDays: 3 };
__atlas.put('l:' + good.deed_uid, good);
const row = { deed_uid: 'I-1-aaaaaaaa', plot: '1-1-1', lock_days: null, unlock_date: null };
BOARD = { player: 'alice', plots: [row] };
reconcilePlotLockPlans(BOARD);
if (!STAGED_PLOT_LOCKS.has(good.deed_uid)) throw Error('the plan was not loaded');
// the lock facts of the plot are not known yet: the plan stays (blocked), it is never deleted
reconcilePlotLockPlans({ player: 'alice', plots: [{ deed_uid: 'I-1-aaaaaaaa', plot: '1-1-1' }] });
if (!STAGED_PLOT_LOCKS.has(good.deed_uid)) throw Error('unknown lock facts deleted the plan');
// another device added a plan: this page shows it, and its own next save keeps it
const second = { deed_uid: 'I-3-cccccccc', plot: '3', lock_days: null, unlock_date: null };
BOARD = { player: 'alice', plots: [row, second, { deed_uid: 'I-2-bbbbbbbb', plot: '2', lock_days: 3, unlock_date: null }] };
__atlas.put('l:I-2-bbbbbbbb', { deed_uid: 'I-2-bbbbbbbb', action: 'unlock', baselineDays: 3, baselineUnlockDate: null, lockDays: 3 });
if (!STAGED_PLOT_LOCKS.has('I-2-bbbbbbbb')) throw Error('the other device\'s lock is not shown');
reconcilePlotLockPlans(BOARD);
if (!togglePlotLock(second)) throw Error('could not stage');
await __saved();
const saved = () => [...__atlas.changes.keys()].sort().join(',');
if (saved() !== 'l:I-1-aaaaaaaa,l:I-2-bbbbbbbb,l:I-3-cccccccc') throw Error('a save lost a plan: ' + saved());
togglePlotLock(second); await __saved();   // the player's own Undo is final
if (saved().includes('I-3')) throw Error('Undo did not remove it');
__atlas.put('l:I-1-aaaaaaaa', null);        // undone on the other device
if (STAGED_PLOT_LOCKS.has(good.deed_uid)) throw Error('an undone lock is still shown');
})().then(() => process.exit(0), error => { console.error(error); process.exit(1); });
""", entry=PLOT_LOCK)
