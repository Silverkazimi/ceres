"""Several transactions signed from Changes are reported together in its footer."""

from .vm_context import run_in_module_context


_SETUP = r"""
    document.createElement = () => ({addEventListener() {}, setAttribute() {}, replaceChildren() {}, style: {setProperty() {}}, classList: {add() {}}});
    document.body.appendChild = () => {};
    const footer = () => changesTransactionStatusHtml();
    const has = (...texts) => texts.forEach((text) => { if (!footer().includes(text)) throw Error(`missing "${text}": ${footer()}`); });
    const not = (...texts) => texts.forEach((text) => { if (footer().includes(text)) throw Error(`unexpected "${text}": ${footer()}`); });
    const run = (...ids) => { CERES_BATCH = {lines: ids.map((txId, index) => ({index, chunk: {txId}, state: txId ? 'is-sent' : 'is-pending', text: txId ? 'Submitted' : 'waiting for wallet'}))}; };
    const tell = (title, detail, tone, txId, more = {}) => setConfirmationBannerState(title, detail, tone, {txId, inChanges: true, ...more});
    const confirm = (txId) => tell('Transaction confirmed', 'Confirmed in game', 'success', txId);
"""


def test_a_refused_transaction_stays_named_after_a_later_one_succeeds() -> None:
    """Changes used to show only the latest transaction: a game refusal of transaction 1 vanished behind
    transaction 2's green "Transaction confirmed"."""
    run_in_module_context(_SETUP + r"""
        run('one', 'two');
        tell('The game refused this operation', 'The plot is full.', 'danger', 'one');
        has('Batch partially completed', 'Transaction 1 of 2: The game refused this operation (The plot is full)');
        confirm('two');
        has('Transaction 1 of 2: The game refused this operation (The plot is full). 1 of 2 confirmed', 'tone-danger');
        not('tone-success');
    """)


def test_a_mismatch_or_escalation_keeps_its_reason() -> None:
    run_in_module_context(_SETUP + r"""
        run('one', 'two');
        confirm('one');
        has('Batch in progress', '1 of 2 confirmed'); not('Transaction 1 of 2:');
        tell('Still not confirmed', 'Check the game.', 'caution', 'two', {state: 'is-unresolved'});
        has('Batch in progress', 'Transaction 2 of 2: Still not confirmed (Check the game). 1 of 2 confirmed');
        tell('Game state does not match', '', 'danger', 'two');
        has('Batch partially completed', 'Transaction 2 of 2: Game state does not match. 1 of 2 confirmed');
    """)


def test_a_finished_run_reports_its_own_result() -> None:
    run_in_module_context(_SETUP + r"""
        run('one', 'two');
        confirm('one'); confirm('two');
        has('Transaction confirmed', 'tone-success'); not('Batch');
        run('three', 'four');
        confirm('three');
        tell('The change is confirmed.', 'The board could not be re-read.', 'caution', 'four', {state: 'is-confirmed-stale', phase: 'confirmed-partial'});
        has('The change is confirmed.', 'The board could not be re-read.'); not('Batch');
    """)


def test_cancelling_the_last_wallet_prompt_blames_only_that_transaction() -> None:
    run_in_module_context(_SETUP + r"""
        CERES_BROADCAST_ACTIVE = 1;
        run('one', null);
        tell('Transaction sent', 'Waiting.', 'info', 'one', {state: 'is-sent'});
        Object.assign(CERES_BATCH.lines[1], {state: 'is-aborted', text: 'Not sent', detail: 'The wallet request was cancelled.'});
        tell('Broadcast did not start', 'The wallet request was cancelled.', 'danger', null, {state: 'is-failed'});
        has('Batch partially completed', 'Transaction 2 of 2: Not sent (The wallet request was cancelled). 0 of 2 confirmed'); not('Transaction 1 of 2:');
        confirm('one');
        has('Batch partially completed', 'Transaction 2 of 2: Not sent (The wallet request was cancelled). 1 of 2 confirmed', 'tone-danger');
        // Nothing sent at all is not a partial completion.
        run(null, null);
        CERES_BATCH.lines.forEach((line) => Object.assign(line, {state: 'is-aborted', text: 'Not sent'}));
        tell('Broadcast did not start', 'The wallet request was cancelled.', 'danger', null, {state: 'is-failed'});
        has('Broadcast did not start', 'The wallet request was cancelled.'); not('Batch');
    """)


def test_an_earlier_run_never_labels_a_later_message() -> None:
    run_in_module_context(_SETUP + r"""
        run('one', 'two');
        tell('The game refused this operation', 'The plot is full.', 'danger', 'one');
        confirm('two');
        CERES_BROADCAST_ACTIVE = 1;
        run(null, null);
        renderConfirmationBanner();
        has('Batch partially completed', 'Transaction 1 of 2'); not('tone-success'); // the earlier result stays while the next run waits for the wallet
        CERES_BROADCAST_ACTIVE = 0;
        run('one', 'two');
        CERES_BATCH.lines[0].state = 'is-failed';
        tell('Worksite transaction not sent', 'Nothing changed.', 'danger', null, {state: 'is-failed'});
        has('Worksite transaction not sent', 'Nothing changed.'); not('Batch', 'Transaction 1 of 2');
        tell('Ready to sign', 'Your staged changes are ready to sign.', 'info', null);
        has('Ready to sign'); not('Batch');
        confirm('unrelated');
        has('Transaction confirmed', 'tone-success'); not('Batch');
    """)


# Runs the real signing loop: transaction 1 is signed and confirms, transaction 2 ends the way `SECOND` says.
_SIGN = r"""
(async () => {
    const chunks = [{operations: []}, {operations: []}];
    const target = {scope: 'portfolio'};
    const review = {payload: {account: 'alice', chunks}, stagedSnapshot: [], confirmationInChanges: true};
    CERES_PREVIEWS.set(previewKey(target), review);
    CURRENT_PLAYER = 'alice';
    S.CERES_CHECKOUT_OPEN = true;
    walletReady = () => true;
    freshReviewForSigning = async () => review;
    setVerificationNotice = () => {};
    renderCheckoutSurface = () => {};
    prepareSigningBatch = async () => null;
    let prompts = 0;
    requestSignatureThroughGate = async () => {
      prompts += 1;
      if (prompts === 1) return {txId: 'tx-one', blockNum: null, submitted: Promise.resolve()};
      throw SECOND();
    };
    verifyBroadcast = async (chunk, el, txId) => { confirm(txId); return {state: 'domain-confirmed'}; };
    await confirmOperationBroadcast(target);
    if (CERES_BROADCAST_ACTIVE) throw Error('still signing');
    AFTER
})().then(() => process.exit(0), (error) => { console.error(error); process.exit(1); });
"""


def test_the_signing_loop_marks_a_cancelled_second_prompt() -> None:
    run_in_module_context(_SETUP + r"""
        const SECOND = () => Object.assign(Error('The wallet request was cancelled.'), {broadcasted: false});
    """ + _SIGN.replace("AFTER", r"""
        has('Batch partially completed', 'Transaction 2 of 2: Not sent (The wallet request was cancelled). 1 of 2 confirmed');
        not('Transaction 1 of 2:', 'tone-success');
    """))


def test_a_transaction_later_proven_unsent_leaves_the_confirmed_one_alone() -> None:
    """The proof arrives after signing ended. It used to take over transaction 1's id and call that one "Not sent"."""
    run_in_module_context(_SETUP + r"""
        let proveUnsent;
        const SECOND = () => Object.assign(Error('No answer from the wallet.'),
          {ambiguousBroadcast: true, pendingBroadcast: new Promise((_, reject) => { proveUnsent = reject; })});
    """ + _SIGN.replace("AFTER", r"""
        proveUnsent(Object.assign(Error('Hive has no record of this transaction.'), {neverSent: true}));
        for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
        has('Not sent', 'Hive has no record of this transaction.'); not('Transaction 1 of 2');
        const [one, two] = CERES_BATCH.lines;
        if (one.state !== 'is-confirmed' || two.state !== 'is-aborted') throw Error(`${one.state} ${two.state}`);
    """))
