// Keep the payout request timeout outside wallet-claim's confirmation flow. This bounds one HTTP read
// the shared confirmer still owns the transaction confirmation schedule.
export function walletPayoutSignal() {
  return AbortSignal.timeout(8000);
}
// The claim is prepared from the game's and Hive's own answers; after this the button is free again and nothing was signed.
export function claimPreviewSignal() {
  return AbortSignal.timeout(30000);
}
