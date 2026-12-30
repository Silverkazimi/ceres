""": a staged change that leaves the store (undone, signed, done) is remembered as removed, so the other device's copy is not brought back by the sync."""
from pathlib import Path
import subprocess


def test_an_expired_in_flight_record_is_archived_and_an_unrestorable_worksite_plan_is_kept():
    root = Path(__file__).parents[2] / "ceres/static"
    ops = (root / "operations.js").read_text()
    read_fn = ops[ops.index("function readInFlightRecords() {"):ops.index("function writeInFlightRecord")]
    plans = (root / "stage-plans.js").read_text()
    arch = plans[plans.index("function archiveWorksitePlan"):plans.index("async function restoreWorksitePlans")]
    script = """
const assert = require('node:assert/strict');
Object.defineProperty(globalThis, 'navigator', { value: { locks: { request: async (_name, callback) => callback() } }, configurable: true }); // B03: ordinary writes participate too.
const store = {}; globalThis.localStorage = { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
const IN_FLIGHT_RECORD_TTL_MS = 24 * 3600 * 1000; const inFlightStoreKey = () => 'k'; const inFlightStoreFailure = () => { throw new Error('store'); };
const PLANS = { account: 'alice' };
""" + read_fn + arch + """
const old = new Date(Date.now() - 3 * 24 * 3600 * 1000).toISOString();
store.k = JSON.stringify({ version: 1, records: { aa: { txId: 'aa', operations: [1], broadcast_at: old }, bb: { txId: 'bb', operations: [1], broadcast_at: new Date().toISOString() } } });
const out = readInFlightRecords();
assert.equal(out.records.length, 1); assert.equal(out.expired.length, 1);
assert.ok(JSON.parse(store['k:expired']).aa, 'the expired record was destroyed');
archiveWorksitePlan('d1', { target: 'x' }, 'plot_gone');
assert.equal(JSON.parse(store['ceres:stage-plan-unrestored:v1:alice'])[0].plan.target, 'x');
console.log('ok');
"""
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
