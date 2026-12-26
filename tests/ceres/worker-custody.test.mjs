// R-120: the wording shared by the borrowed-worker flag and the tile tooltip (ceres/static/worker-custody.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import { borrowedWorkerText, borrowedWorkerTitle } from '../../ceres/static/worker-custody.js';

test('own card has no wording', () => {
  assert.equal(borrowedWorkerText(null), '');
  assert.equal(borrowedWorkerText({}), '');
  assert.equal(borrowedWorkerTitle(null), '');
});

test('delegated card names its owner', () => {
  assert.equal(borrowedWorkerTitle({ kind: 'delegated' }), 'Delegated card');
  assert.equal(borrowedWorkerText({ kind: 'delegated', owner: 'player0017' }), 'Delegated, not your card. Owned by player0017.');
});

test('rented card shows owner and the formatted rental end', () => {
  const text = borrowedWorkerText({ kind: 'rented', owner: 'player0017', expires_at: '2027-01-05T10:00:00Z' }, () => '5 Jan 2027, 10:00 UTC');
  assert.equal(borrowedWorkerTitle({ kind: 'rented' }), 'Rented card');
  assert.equal(text, 'Rented, not your card. Owned by player0017. Rental ends 5 Jan 2027, 10:00 UTC.');
});

test('unknown owner or end is said, not invented', () => {
  assert.equal(borrowedWorkerText({ kind: 'rented' }), 'Rented, not your card. Owner not reported. Rental end not reported.');
  assert.equal(borrowedWorkerText({ kind: 'rented', expires_at: 'bad' }, () => null), 'Rented, not your card. Owner not reported. Rental ends bad.');
});
