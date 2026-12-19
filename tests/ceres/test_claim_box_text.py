""": the SPS claim box shows only its title, the amounts, the payout figures once confirmed, a rejection reason and
the buttons. No explanatory paragraph, wallet wait line, source tags, operation disclosure or repeated single row."""
from .vm_context import STATIC, run_in_module_context


def test_every_claim_state_shows_only_title_amounts_reason_and_buttons():
    body = """
const one = {total:'205.585',rows:[{label:'Land mining',source:'land',balance:'205.585'}]};
const base = {player:'player0006',busy:false,signing:false,rewards:one,claim:{busy:false,review:null,pending:null,checking:false}};
const row = {nonce:'a'.repeat(16),tx_id:'b'.repeat(40),total:'205.585',status:'pending'};
const payout = {block_num:1,delegated:'51.395',delegates:3,staked:{before:'444443.509',after:'444597.698',change:'154.189'},liquid:{before:'0',after:'50.983',change:'50.983'}};
const strip = h => h.replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' ').trim();
const noise = /<p\\b|wallet-meta|wallet-wait|<details|Show Hive operation|Ceres keeps checking|Checking with the game|nothing is signed|Nothing is signed|stakes the SPS|staked the SPS|auto-claimed|One transaction|30 seconds|Approve the request|\\bland\\b|\\bbattle\\b/;
const states = {
  review: claimHtml({...base,claim:{...base.claim,review:{total:'205.585',rows:one.rows,operations:[['custom_json',{}]],signing_enabled:true}}}),
  asked: claimHtml({...base,signing:true,claim:{...base.claim,pending:{...row,phase:'asked',asked_at:Date.now()}}}),
  sent: claimHtml({...base,claim:{...base.claim,pending:{...row,phase:'sent'}}}),
  checking: claimHtml({...base,claim:{...base.claim,pending:{...row,phase:'checking'}}}),
  retried: claimHtml({...base,claim:{...base.claim,pending:{...row,phase:'retried'}}}),
  finding: claimHtml({...base,claim:{...base.claim,pending:{...row,phase:'finding'}}}),
  late: claimHtml({...base,claim:{...base.claim,pending:{...row,phase:'late',game_answer:'pending'}}}),
  done: claimHtml({...base,claim:{...base.claim,pending:{...row,status:'confirmed',claimed:one.rows,payout}}}),
  doneNoPayout: claimHtml({...base,claim:{...base.claim,pending:{...row,status:'confirmed',claimed:one.rows}}}),
};
for (const [k, h] of Object.entries(states)) if (noise.test(h)) throw Error(k + ' has explanatory text: ' + strip(h));
const want = {
  review: 'Claim SPS rewards Claim total 205.585 SPS Back',
  asked: 'Check Keychain for approval', sent: 'Claim sent', checking: 'Confirming claim', retried: 'Confirming claim', finding: 'Confirming claim',
  late: 'Claim not confirmed Review claim again',
  done: 'SPS rewards claimed Claimed 205.585 SPS Staked SPS +154.189 444,597.698 Liquid SPS +50.983 50.983 To SPS delegators 51.395 Done',
  doneNoPayout: 'SPS rewards claimed Claimed 205.585 SPS Done',
};
for (const [k, t] of Object.entries(want)) if (!strip(states[k]).startsWith(t)) throw Error(k + ': ' + strip(states[k]));
const failed = claimHtml({...base,claim:{...base.claim,pending:{...row,status:'failed',message:'The game rejected this claim: Test reason.'}}});
if (strip(failed) !== 'Claim rejected The game rejected this claim: Test reason. Review claim again') throw Error('failed: ' + strip(failed));
const two = [{label:'Land mining',source:'land',balance:'5'},{label:'Ranked',source:'battle',balance:'2'}];
const r2 = claimHtml({...base,claim:{...base.claim,review:{total:'7',rows:two,operations:[],signing_enabled:false}}});
if (!/Land mining 5 .*Ranked 2/.test(strip(r2)) || /\\bland\\b|\\bbattle\\b/.test(strip(r2))) throw Error('two rows: ' + strip(r2));
if (!r2.includes('<p>Signing is disabled on this server.</p>')) throw Error('signing-off reason missing');
console.log('IR9587_OK');
"""
    result = run_in_module_context(body, entry=STATIC / "wallet-claim.js")
    assert "IR9587_OK" in result.stdout, result.stdout + result.stderr
