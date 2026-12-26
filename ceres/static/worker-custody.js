// R-120: plain words for a staked worker that is not the plot maintainer's own card.
// Staking rented or delegated cards is normal use; this only says whose card it is.
// DOM-free so it can be unit-tested in node; the caller passes its date formatter.

export function borrowedWorkerText(custody, formatInstant = (iso) => iso) {
  if (!custody?.kind) return '';
  const owner = custody.owner ? `Owned by ${custody.owner}` : 'Owner not reported';
  if (custody.kind === 'rented') {
    const ends = custody.expires_at ? formatInstant(custody.expires_at) || custody.expires_at : null;
    return `Rented, not your card. ${owner}. ${ends ? `Rental ends ${ends}.` : 'Rental end not reported.'}`;
  }
  return `Delegated, not your card. ${owner}.`;
}

export function borrowedWorkerTitle(custody) {
  if (!custody?.kind) return '';
  return custody.kind === 'rented' ? 'Rented card' : 'Delegated card';
}
