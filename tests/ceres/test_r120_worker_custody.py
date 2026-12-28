"""R-120: a staked worker that is not the plot maintainer's card carries whose it is.

Staking rented or delegated cards is normal use; the projection only labels them.
"""
from __future__ import annotations

import copy

from ceres.board import _worker_custody, project_board

CARD = {"card_detail_id": 1031, "edition": 21, "card_set": "land", "bcx": 1, "gold": False, "foil": 0}


def test_own_card_has_no_custody():
    assert _worker_custody({**CARD, "player": "player0016"}, True, "player0016") is None


def test_owner_card_with_a_rental_or_delegation_field_is_never_called_not_yours():
    # is_owned is False here (a delegation field is set), but the card's maintainer IS the plot maintainer.
    assert _worker_custody({**CARD, "player": "player0016", "delegated_to": "player03"}, False, "player0016") is None
    assert _worker_custody({**CARD, "player": "player0016", "rental_type": "daily"}, False, "player0016") is None


def test_delegated_card_names_its_owner():
    custody = _worker_custody({**CARD, "player": "player0017", "delegated_to": "player0016"}, False, "player0016")
    assert custody == {"kind": "delegated", "owner": "player0017", "expires_at": None}


def test_rented_card_carries_owner_and_rental_end():
    custody = _worker_custody({
        **CARD, "player": "player0017", "delegated_to": "player0016", "rental_type": "season",
        "expiration_date": "2027-01-05T10:00:00.000Z",
    }, False, "player0016")
    assert custody == {"kind": "rented", "owner": "player0017", "expires_at": "2027-01-05T10:00:00.000Z"}


def test_missing_owner_and_end_stay_unknown_not_invented():
    assert _worker_custody({**CARD, "rental_type": "daily"}, False, "player0016") == {"kind": "rented", "owner": None, "expires_at": None}


def _workers_by_ref(board):
    return {w["asset_ref"]: w for row in board["plots"] for w in row.get("workers", [])}


def test_projection_marks_borrowed_workers_and_leaves_own_cards_alone(report, details_by_id):
    """Through _plot_row, where the real ownership decision is made (player vs plot maintainer, rental, delegation)."""
    report = copy.deepcopy(report)
    owners = {p["deed_uid"]: p["facts"].get("owner") for p in report["plots"]}
    workers = [w for w in report["workers"] if owners.get(w.get("stake_ref_uid"))]
    borrowed, own = workers[0], workers[1]
    plot_owner = owners[borrowed["stake_ref_uid"]]
    borrowed.update(player="player_lender", delegated_to=plot_owner, rental_type="season",
                    expiration_date="2027-01-05T10:00:00.000Z")
    own.update(player=owners[own["stake_ref_uid"]], delegated_to=None, rental_type=None)

    rows = _workers_by_ref(project_board(report, details_by_id))
    assert rows[borrowed["asset_ref"]]["is_owned"] is False
    assert rows[borrowed["asset_ref"]]["custody"] == {
        "kind": "rented", "owner": "player_lender", "expires_at": "2027-01-05T10:00:00.000Z"}
    assert rows[own["asset_ref"]]["is_owned"] is True
    assert rows[own["asset_ref"]]["custody"] is None


def test_editor_carries_custody_onto_the_tile_tooltip_tag_and_phone_sheet():
    from pathlib import Path
    editor = Path("ceres/static/editor.js").read_text(encoding="utf-8")
    assert "custody: asset.custody || null," in editor
    assert "const tags = tileTagsHtml(foremanBadge, kinBadges, borrowedFlag, coolingFlag);" in editor
    assert "occupant?.custody?.kind) tip = { ...tip, foot:" in editor
    assert "occupant.custody?.kind ? [{ name: 'Card', effect: borrowedWorkerText(occupant.custody) }]" in editor
    assert "borrowed.textContent = borrowed.dataset.short" in editor  # shortens instead of being cut off (B-5)
