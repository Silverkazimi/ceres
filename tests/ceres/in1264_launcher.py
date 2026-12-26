"""IN-1264 test launcher: starts the REAL Ceres app (`ceres.__main__.main`) after seeding routing previews into the server's own
preview store, the one thing the real preview endpoint would build from live Splinterlands quotes. Used only by
test_in1264_routing_browser.py (`python3 in1264_launcher.py --port N ...`; the preview file is named by IN1264_PREVIEWS)."""
import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ceres import harvest_evidence, harvest_routing as routing, routing_plan  # noqa: E402
from tests.ceres.test_routing_v2_service import _preview  # noqa: E402


def seeded_preview(player: str, quantity: str) -> dict:
    """The repo's own offline preview, re-compiled for a different sale size (a different size gives different member nonces)."""
    base = _preview(player)
    rule = dict(base["rules"][0], quantity=quantity)
    pool = routing.Pool(1, "GRAIN", routing.amount("1000"), routing.amount("1000"), routing.amount("1000"), False)
    quote = routing.swap_quote("GRAIN", "DEC", quantity, {"GRAIN": pool}, "2.5")
    step = dict(base["steps"][0], quantity=quantity, quote=quote.public())
    manifest = routing_plan.compile_manifest(rules=[rule], steps=[step], pools={"GRAIN": pool}, account=player, regions=1, enabled_kinds={"sale_dec"})
    # a run starts only from a preview of the stored setup, which carries this binding.
    return dict(copy.deepcopy(base), rules=[rule], steps=[step], manifest=manifest, setup_revision=1, setup_etag='"g:1"')


def main() -> None:
    player = os.environ["IN1264_PLAYER"]
    saved = [harvest_evidence.save_preview(player, seeded_preview(player, quantity)) for quantity in ("10", "11", "12", "13")]
    Path(os.environ["IN1264_PREVIEWS"]).write_text(json.dumps(saved), encoding="utf-8")
    from ceres.__main__ import main as ceres_main
    sys.argv = ["ceres"] + sys.argv[1:]
    ceres_main()


if __name__ == "__main__":
    main()
