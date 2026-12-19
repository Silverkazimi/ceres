// Keep the payout request timeout outside wallet-claim's confirmation flow. This bounds one HTTP read
// the shared confirmer still owns the transaction confirmation schedule.
export function walletPayoutSignal() {
  return AbortSignal.timeout(8000);
}
