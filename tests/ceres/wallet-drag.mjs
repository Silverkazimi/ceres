import fs from 'node:fs';
import assert from 'node:assert/strict';

// Contract checks for the installed Pointer Events path; browser interaction is
// exercised separately by the headless Playwright harness when Chromium runs.
const source = fs.readFileSync('ceres/static/wallet-resources.js', 'utf8');
const css = fs.readFileSync('ceres/static/wallet.css', 'utf8');
assert.match(source, /event\.pointerType !== 'mouse'/);
assert.match(source, /event\.button !== 0/);
assert.match(source, /Math\.abs\(dx\) > 5/);
assert.match(source, /scrollLeft = drag\.scroll - dx/);
assert.match(source, /setPointerCapture\?\.\(event\.pointerId\)/);
assert.match(source, /pointercancel/);
assert.match(source, /stopImmediatePropagation\(\)/);
assert.match(source, /dragstart/);
assert.ok(source.includes("target?.closest?.('#wallet-picker .edge-tray, .wallet-tabs--icons')"));
assert.match(css, /#wallet-picker \.edge-tray img \{ -webkit-user-drag: none; \}/);
assert.match(css, /#wallet-picker \.edge-tray.is-dragging \{ cursor: grabbing; user-select: none; \}/);
console.log('actual picker Pointer Events contract checks passed');
