from pathlib import Path

from .vm_context import run_in_module_context


def test_completion_reviews_workers_and_advances_only_after_game_confirmation():
    entry = Path(__file__).parents[2] / "ceres/static/construction-review.js"
    run_in_module_context(r"""
    (async () => {
      const row = {deed_uid:'mine', worksite_completion:{grain_cost:25}};
      const workers = Array.from({length:15}, (_, index) => ({
        index:index + 5, occupant:{name:'Worker ' + (index + 1), asset_ref:'card-' + index},
      }));
      const transactions = [];
      let removed = false;
      let refreshed = 0;
      let walletApprovals = 0;
      let verifies = 0;
      BOARD = {player:'alice', plots:[row]};
      worksiteOverflowWorkers = () => removed ? [] : workers;
      refreshConfirmedPlot = async () => { refreshed++; };
      registerReview = async () => ({actionId:'review'});
      const op = payload => ['custom_json', {json:JSON.stringify(payload)}];
      const operations = [op({deed_uid:'mine', unstake:{cards:workers.map(({occupant}) =>
        ({card_uid:occupant.asset_ref})), items:[]}, stake:{cards:[], items:[]}, n:'123'})];
      const feed = {account:'alice', grainCost:25, chunk:{operations:[op({deed_uid:'mine', project_id:'new', n:'456'})]}};
      prepareWorksiteCompletion = async () => {
        if (!removed) throw Error('Must never prepare completion before removing workers');
        return feed;
      };
      fetch = async (_url, request) => {
        const { moves } = JSON.parse(request.body);
        if (moves.length !== workers.length || !moves.every(move => move.deed_uid === 'mine' && move.action === 'unstake')) {
          throw Error('Only the required worker removals should be quoted');
        }
        return {ok:true, json:async () => ({account:'alice', key_tier:'Posting', chunks:[{operations}]})};
      };
      requestSignatureThroughGate = async (_account, proposed) => {
        walletApprovals++;
        if (walletApprovals === 1) throw Error('The wallet did not approve this signature. Nothing was sent.');
        transactions.push(proposed);
        return {txId:'tx-' + walletApprovals, submitted:Promise.resolve()};
      };
      let resolveUnstake;
      const waitForUnstake = new Promise(resolve => { resolveUnstake = resolve; });
      let checkingUnstake;
      const reachedVerification = new Promise(resolve => { checkingUnstake = resolve; });
      confirmAction = async ({operations: sent}) => {
        verifies++;
        if (sent === operations) {
          checkingUnstake();
          await waitForUnstake;
          removed = true;
        }
        return {state:'confirmed'};
      };
      const redraw = () => {};
      const live = async () => row;
      await openConstructionReview({deedUid:'mine', toLabel:'Ore Mine', row}, live, redraw);
      const review = currentConstructionReview();
      const html = constructionReviewHtml(review, '');
      if (review.step.kind !== 'unstake' || !html.includes('Worker 15') || !html.includes('Pay 25 Grain') ||
          CERES_STAGE.length || walletApprovals) throw Error('Review must list exact workers without staging or signing');
      await signConstructionStep(live, redraw);
      if (!review.error.includes('Nothing was sent') || transactions.length || verifies || review.busy ||
          review.pending || review.step.kind !== 'unstake') throw Error('Wallet decline must stay on the same step');
      const unstake = signConstructionStep(live, redraw);
      await reachedVerification;
      if (!review.pending || review.step.kind !== 'unstake' || refreshed) throw Error('Wait for game confirmation');
      await signConstructionStep(live, redraw);
      if (transactions.length !== 1) throw Error('Do not resend or auto-sign while pending');
      resolveUnstake();
      await unstake;
      if (review.step.kind !== 'complete' || !review.unstaked || transactions.length !== 1 || refreshed !== 1)
        throw Error('Confirmed unstake must refresh and show completion for separate approval');
      await signConstructionStep(live, redraw);
      if (!review.done || transactions.length !== 2 || refreshed !== 2 || CERES_STAGE.length)
        throw Error('Completion must confirm, refresh, and leave the staging queue untouched');
    })();
    """, entry=entry)
