"""Invented five-ore harvest, rewards and projection for offline tests."""
import json

EXPECTED = dict(IRON=5400, TIN=1800, COPPER=900, RHODIUM=630, VANADIUM=270)
FOOD, TOTAL = 123.45, 9000
DISPLAY_CHILD, DISPLAY_PARENT = "270.00", "9,000.00"


def lookup():
    body = dict(op="harvest_resources", region_uid="PR-BRL-41", deed_uids=["I-TEST-ORE-1"], n="synthetic")
    splits = [dict(resource_symbol=s, resource_amount=10*n, tax_amount=n, received_amount=9*n)
              for s, n in zip(EXPECTED, [600, 200, 100, 70, 30])]
    row = dict(deed_uid=body["deed_uids"][0], region_number=41, result_message="Successful",
               resource_symbol="IRON", resource_amount=10000, tax_amount=1000, received_amount=9000,
               grain_eaten=FOOD, grain_rewards_eaten=0, dec_spent=0, inputs_consumed=[], split_results=splits)
    result = dict(success=True, result=dict(success=True, data=row))
    return dict(trx_info=dict(id="a"*40, player="sample01", type="land_operation", success=True,
                              data=json.dumps(body), result=json.dumps(result)))


def rewards_data():
    return [dict(resource_symbol=s, amount_received=n, amount_taxed=n//9, claim_amount=n*10//9)
            for s, n in EXPECTED.items()]


def preview_data():
    return dict(deed_uid="I-TEST-ORE-1", facts=dict(region="PR-BRL-41", worksite_type="Ore Mine"),
                staking_facts=dict(total_base_pp_after_cap=101500),
                worksite_facts=dict(token_symbol="IRON", is_harvesting=True, last_action_time="2026-12-16T00:00:00Z",
                                    hours_since_last_op=1, projected_amount_received=100, rewards_per_hour=50,
                                    grain_req_per_hour=1000, grain_required=1000, resource_recipe=[]))
