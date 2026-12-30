"""Card moves and an upgrade plan's combine read the game's answer in their own code. That answer must end the right to sign, or the other device keeps
saying "Signed. Ceres is checking the result." for as long as this page stays open."""
from __future__ import annotations

import pytest

from tests.ceres.test_shared_changes_builds import page

OPS = "[['custom_json', { id: 'sm_stake_change', required_auths: [], required_posting_auths: ['alice'], json: JSON.stringify({ deed_uid: '', n: 'Verdict001' }) }]]"


@pytest.mark.parametrize("state, outcome", [("domain-confirmed", "placed"), ("game-refused", "refused"), ("domain-mismatch", "refused"),
                                            ("domain-not-applied", "refused"), ("chain_absent", None)])
def test_the_answer_for_a_card_move_ends_its_right(state, outcome):
    out = page(f"""
const ended = [];
endRight = async (right, how, txId) => {{ ended.push([how, txId]); }};
__atlas.put('m:|worker|0', {{ action: 'stake', asset_ref: 'c1', deed_uid: '', group_id: 'worker', slot_index: 0 }});
const operations = {OPS};
await askRight('alice', {{ ids: ['m:|worker|0'], reviewed: reviewed(['m:|worker|0']) }}, operations, 'signs');
setConfirmationBannerState = setVerificationNotice = setVerificationNotices = refreshConfirmedPlot = () => {{}};
scheduleCheckoutVerificationPoll = () => true;
fetch = async () => ({{ ok: true, status: 200, json: async () => ({{ state: '{state}' }}) }});
await verifyBroadcast({{ operations }}, null, 'ab'.repeat(20), {{ stagedSnapshot: [], payload: {{ account: 'alice', chunks: [] }} }}).catch(() => {{}});
out.ended = ended;
""")
    assert out["ended"] == ([[outcome, "ab" * 20]] if outcome else []), out
