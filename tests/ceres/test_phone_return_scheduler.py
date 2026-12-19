""": final connected focus survives delayed stage-impact redraw."""
import pytest
from .phone_return_scheduler import check_scheduler

CASES = [
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt=None),
    dict(kind="choice", page=0, sheet=0, reduced=True, redraw=False, interrupt=None),
    dict(kind="back", page=206, sheet=73, reduced=False, redraw=False, interrupt=None),
    dict(kind="back", page=0, sheet=0, reduced=True, redraw=False, interrupt=None),
    dict(kind="choice", page=206, sheet=73, reduced=False, redraw=True, interrupt=None),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="wheel"),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="reopen"),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="teardown"),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt=None, lateImpact=True),
    dict(kind="choice", page=0, sheet=0, reduced=True, redraw=False, interrupt=None, lateImpact=True),
    dict(kind="choice", page=206, sheet=73, reduced=False, redraw=False, interrupt=None, lateImpact=True),
    dict(kind="choice", page=206, sheet=73, reduced=False, redraw=False, interrupt=None, lateImpact=True, repeatRedraw=True),
    dict(kind="choice", page=206, sheet=73, reduced=False, redraw=False, interrupt=None, lateImpact=True, midRedraw=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="teardown", interruptFrame=20, lateImpact=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="reopen", interruptFrame=20, lateImpact=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="wheel", interruptFrame=20, lateImpact=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt="focus", interruptFrame=20, lateImpact=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt=None, lateImpact=True, impactError=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt=None, lateImpact=True, impactReject=True),
    dict(kind="choice", page=206, sheet=0, reduced=False, redraw=False, interrupt=None, lateImpact=True, neverImpact=True),
]

@pytest.mark.parametrize("cfg", CASES, ids=lambda c: f"{c['kind']}-{c['page']}-{c['sheet']}-{c.get('interrupt') or ('impact' if c.get('lateImpact') else 'return')}-{'repeat' if c.get('repeatRedraw') else 'error' if c.get('impactError') else 'stalled' if c.get('neverImpact') else 'normal'}")
def test_phone_return_scheduler(cfg):
    result = check_scheduler(cfg)
    if cfg.get("lateImpact") and not cfg.get("neverImpact") and not cfg.get("interrupt"):
        events = result["events"]
        impact = next(i for i, e in enumerate(events) if e["event"] == "impact-response")
        assert any(e["event"] == "focus" for e in events[:impact])
        assert any(e["event"] == "redraw" for e in events[impact + 1:])
        assert any(e["event"] == "focus" and e["connected"] for e in events[impact + 1:])
