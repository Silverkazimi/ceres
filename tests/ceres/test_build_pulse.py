""": signed construction waits stay visible without a call to act."""
from pathlib import Path

from .vm_context import run_in_module_context

STATIC = Path(__file__).parents[2] / "ceres" / "static"


def test_pending_status_pulses_only_for_unsigned_stages():
    run_in_module_context(
        r"""
function assert(ok, message) { if (!ok) throw new Error(message); }
const row = {deed_uid:'ir9764', assets_loaded:true, badges:[], capacity:{}, workers:[], bonus:{},
  pending_change:{to:'STONE', to_label:'Quarry', ready_at:'2099-01-01T00:00:00Z', stalled:false}};
let status = badgeStripStatus(row);
assert(status.kind === 'pending' && status.pulse === false, 'construction alone must be static');
assert(badgeStripHtml(row).includes('is-pending is-static'), 'construction keeps a static pending clock');
CERES_STAGE.push({deed_uid:'ir9764', action:'stake', asset_ref:'card-ready'});
status = badgeStripStatus(row);
assert(status.pulse === true, 'unsigned ready stage must pulse even during construction');
assert(!badgeStripHtml(row).includes('is-pending is-static'), 'ready stage animates the clock');
CERES_STAGE[0].cooldown = {ready:false, state:'unstaked'};
status = badgeStripStatus(row);
assert(status.pulse === true, 'unsigned blocked stage must pulse');
CERES_STAGE[0].txId = 'signed-tx';
status = badgeStripStatus(row);
assert(status.kind === 'pending' && status.pulse === false, 'signed stage no longer needs action');
""",
        entry=STATIC / "badges.js",
    )


def test_static_clock_has_no_animation_and_row_follows_pulse_flag():
    css = (STATIC / "ceres.css").read_text()
    assert ".badge-status-glyph.is-pending.is-static { animation: none;" in css
    rows = (STATIC / "rows.js").read_text()
    overlay = (STATIC / "badge-overlay.js").read_text()
    assert "badgeStripStatus(row).pulse ? ' row-pending'" in rows
    assert "barRow.dataset.pending = row && badgeStripStatus(row).pulse ? 'true' : 'false';" in overlay
