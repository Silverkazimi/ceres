import fs from 'node:fs';
import assert from 'node:assert/strict';

// Contract checks for the installed Pointer Events path; browser interaction is
// exercised separately by the headless Playwright harness when Chromium runs.
const source = fs.readFileSync('ceres/static/horizontal-drag.js', 'utf8');
const wallet = fs.readFileSync('ceres/static/wallet-resources.js', 'utf8');
const roster = fs.readFileSync('ceres/static/rows.js', 'utf8');
const css = fs.readFileSync('ceres/static/wallet.css', 'utf8');
assert.match(source, /event\.pointerType !== 'mouse'/);
assert.match(source, /event\.button !== 0/);
assert.match(source, /Math\.abs\(dx\) > 5/);
assert.match(source, /scrollLeft = drag\.scroll - dx/);
assert.match(source, /setPointerCapture\?\.\(event\.pointerId\)/);
assert.match(source, /pointercancel/);
assert.match(source, /stopImmediatePropagation\(\)/);
assert.match(source, /dragstart/);
assert.ok(wallet.includes("bindHorizontalDrag('.wallet-tabs--icons')"));
assert.ok(roster.includes(`bindHorizontalDrag('.slot-editor .slot-group[data-group-id="worker"] > .slot-grid')`));
console.log('actual picker Pointer Events contract checks passed');
