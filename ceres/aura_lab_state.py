"""L20-1-4 / L20-1-7 (IN-1459, plan land20-integration-plan-2026-11-25 lanes 1-4 and 1-7): the game-rules record's
entry "Aura Lab worksite: live or ended".

The game has announced that Aura Lab worksites end with the buildings release: each Aura Lab plot changes to another
worksite type at its first harvest after the release, and the Aura Lab permit (`PERMIT.AL`) turns into a Level 3 Aura
Lab blueprint. Until the release is seen, Ceres keeps offering the Aura Lab worksite as today and shows one line saying
it is announced to end. Once the release is seen, the entry turns to "ended" and stays there:

- **The switch (plan, queue 1-4).** The entry turns to "ended" when a capture or the release check sees a building
  anywhere, or a blueprint among the account's items. A building is a plot whose project type is of the family
  `building` (the family rule of queue 1-3: the part of the project type before its first `_`), or whose worksite type
  names one of the announced buildings other than the Aura Lab itself. A blueprint is a balance token that reads as one
  (the same pattern as `tools/land2_release_check.py`). Nothing else switches it: no date, no timer, no guess.
- **One way.** Nothing in Ceres turns it back to "live"; only a session can, with `reset --apply` below.
- **After "ended" (queue 1-4):** the Aura Lab target is no longer offered, staged or built, and the permit line is gone.
- **After "ended" (queue 1-7):** a missing `PERMIT.AL` reads as "ended", never as an error or a zero that blocks; an
  Aura Lab plot's first harvest marks the plot "awaiting a fresh read", and until a capture started after that harvest
  has read the plot, no worksite change is offered or staged for it (`reread_pending`).

Storage: `<config.root>/game_rules/aura_lab.json` in the server's private store, next to the fee record of queue 1-1
(`ceres/game_rules.py` on branch l20-1-1), never in the repository and never in a browser. A missing file is "live"
(today). An unreadable file is also "live" -- today's behaviour -- and is logged; it never stops anything.
Every switch and every reset is appended to `<root>/game_rules/log.jsonl` (the log queue 1-1 uses) with its evidence.

MERGE SEAM with queue 1-1: this is a separate file in the record's folder, so the two lanes never write the same file.
When 1-1 lands, `ceres.game_rules` may re-export `aura_lab_state()`; nothing else needs to line up except `configure`
(both are called from `create_app` with `config.root`).

Session commands (dry run unless `--apply`):
    python3 -m ceres.aura_lab_state show [--root R]
    python3 -m ceres.aura_lab_state observe-report <release-check --save file> [--root R] [--apply]
    python3 -m ceres.aura_lab_state reset [--root R] [--apply]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

LIVE = "live"
ENDED = "ended"
STATES = (LIVE, ENDED)

# The family rule of queue 1-3 (`praetoria.land_reallocate.is_unknown_structure_row`): a project type's family is the
# part before its first "_", and "worksite_*" is the worksite family. A building's family is "building".
BUILDING_FAMILY = "building"
# The announced first buildings (whitepaper of 2026-11-25), minus "Aura Lab", which today names the worksite.
ANNOUNCED_BUILDING_NAMES = frozenset({"mill", "sawmill", "blast furnace", "foundry", "runology tower"})
# Same pattern as `tools/land2_release_check.py::_BLUEPRINT` (pinned by tests/ceres/test_l20_1_4_aura_lab.py).
BLUEPRINT_TOKEN = re.compile(r"BLUEPRINT|BLUEPRNT|^BP[._-]", re.I)
AURA_LAB_WORKSITE = "Aura Lab"

_lock = threading.Lock()
_root: Path | None = None  # unconfigured (a bare import, a unit test): "live", nothing read or written
_cache: tuple[tuple[int, int] | None, dict[str, Any]] | None = None


def configure(root: Path | str | None) -> None:
    """Called by `create_app` with `config.root` (tests call it with a temporary folder, or None)."""
    global _root, _cache
    _root = None if root is None else Path(root)
    _cache = None


def _folder() -> Path:
    if _root is None:
        raise RuntimeError("aura_lab_state is not configured")
    return _root / "game_rules"


def _path() -> Path:
    return _folder() / "aura_lab.json"


def _empty() -> dict[str, Any]:
    return {"version": 1, "aura_lab_worksite": LIVE, "ended_at": None, "ended_by": None, "reread": {}}


def _read() -> dict[str, Any]:
    """The entry as stored; `_empty()` when missing or unreadable. Cached on the file's mtime and size."""
    global _cache
    if _root is None:
        return _empty()
    path = _path()
    try:
        stat = path.stat()
        key: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        key = None
    except OSError as exc:
        logger.warning("aura_lab_state unreadable (%s); Ceres keeps today's Aura Lab behaviour", type(exc).__name__)
        return _empty()
    if _cache is not None and _cache[0] == key:
        return _cache[1]
    if key is None:
        record = _empty()
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("aura_lab_worksite") not in STATES:
                raise ValueError("record")
            record = {**_empty(), **data}
            if not isinstance(record["reread"], dict):
                record["reread"] = {}
        except (OSError, ValueError, TypeError):
            logger.warning("aura_lab_state unreadable; Ceres keeps today's Aura Lab behaviour")
            record = _empty()
    _cache = (key, record)
    return record


def _save(record: dict[str, Any]) -> None:
    global _cache
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"aura_lab.json.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(record, sort_keys=True, indent=1), encoding="utf-8")
    os.replace(tmp, _path())
    _cache = None


def _log(entry: dict[str, Any]) -> None:
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "log.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": int(time.time()), "record": "aura_lab_worksite", **entry}, sort_keys=True, default=str) + "\n")


def aura_lab_state() -> str:
    """"live" (today, and whenever the entry is missing or unreadable) or "ended"."""
    return _read()["aura_lab_worksite"]


def is_ended() -> bool:
    return aura_lab_state() == ENDED


def is_live() -> bool:
    return not is_ended()


# what counts as the release being seen


def is_building(project_type: Any = None, worksite_type: Any = None) -> bool:
    project = str(project_type or "").strip().lower()
    if project and not project.startswith("worksite_") and project.split("_", 1)[0] == BUILDING_FAMILY:
        return True
    return str(worksite_type or "").strip().lower() in ANNOUNCED_BUILDING_NAMES


def is_blueprint(token: Any) -> bool:
    return bool(BLUEPRINT_TOKEN.search(str(token or "").strip()))


def evidence_in_capture(report: dict[str, Any] | None, balance_rows: Iterable[Any] | None) -> dict[str, Any] | None:
    """The first sign of the release in one capture: a building plot, or a blueprint among the balances. None if none."""
    for plot in (report or {}).get("plots") or []:
        if not isinstance(plot, dict):
            continue
        project = (plot.get("worksite_facts") or {}).get("project_type")
        kind = (plot.get("facts") or {}).get("worksite_type")
        if is_building(project, kind):
            return {"kind": "building", "deed_uid": plot.get("deed_uid"), "project_type": project, "worksite_type": kind}
    for row in balance_rows or []:
        if isinstance(row, dict) and is_blueprint(row.get("token")):
            return {"kind": "blueprint", "token": str(row.get("token"))}
    return None


def evidence_in_release_report(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """The same question for a saved `tools/land2_release_check.py --save` report."""
    report = report or {}
    for project in report.get("new_project_types") or []:
        if is_building(project):
            return {"kind": "building", "project_type": project}
    for kind in report.get("new_worksite_types") or []:
        if is_building(None, kind):
            return {"kind": "building", "worksite_type": kind}
    blueprints = (report.get("account_items") or {}).get("blueprints") or {}
    for token in blueprints:
        if is_blueprint(token):
            return {"kind": "blueprint", "token": str(token)}
    return None


def mark_ended(evidence: dict[str, Any], source: str) -> bool:
    """Turn the entry to "ended" (once). Returns True when this call switched it."""
    with _lock:
        record = dict(_read())
        if record["aura_lab_worksite"] == ENDED:
            return False
        record.update(aura_lab_worksite=ENDED, ended_at=int(time.time()), ended_by={"source": source, **evidence}, reread={})
        _save(record)
        _log({"event": "ended", "source": source, "evidence": evidence})
    logger.info("aura_lab_state: Aura Lab worksite ended (%s, %s)", source, evidence.get("kind"))
    return True


def observe_capture(report: dict[str, Any] | None, balance_rows: Iterable[Any] | None, read_started_at: float | None) -> None:
    """Called by every capture once its plots and balances are in. Never raises: a capture never fails for this."""
    try:
        if is_live():
            evidence = evidence_in_capture(report, balance_rows)
            if evidence is not None:
                mark_ended(evidence, "capture")
            return
        if read_started_at is None:
            return
        seen = {str(p.get("deed_uid")) for p in (report or {}).get("plots") or [] if isinstance(p, dict) and p.get("deed_uid")}
        with _lock:
            record = dict(_read())
            reread = dict(record.get("reread") or {})
            done = [deed for deed, at in reread.items() if deed in seen and float(at) < float(read_started_at)]
            if not done:
                return
            for deed in done:
                reread.pop(deed, None)
            record["reread"] = reread
            _save(record)
    except Exception as exc:  # noqa: BLE001 -- best effort by contract
        logger.warning("aura_lab_state observe_capture failed: %s", type(exc).__name__)


# queue 1-7: the Aura Lab plot's first harvest after the release


def aura_lab_deeds(report: dict[str, Any] | None, *, deed_uids: Iterable[str] | None = None,
                   region_uids: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """Aura Lab plots of `report` within the given deeds or regions: [{"deed_uid", "plot"}], board order."""
    deeds = {str(d) for d in deed_uids or []}
    regions = {str(r) for r in region_uids or []}
    out = []
    for plot in (report or {}).get("plots") or []:
        facts = (plot or {}).get("facts") or {}
        if str(facts.get("worksite_type") or "").strip() != AURA_LAB_WORKSITE:
            continue
        deed = str(plot.get("deed_uid") or "")
        if deed in deeds or str(facts.get("region") or "") in regions:
            out.append({"deed_uid": deed, "plot": facts.get("plot")})
    return out


AURA_LAB_CHANGE_LINE = "The game changes this worksite's type at this harvest"


def harvest_changes(report: dict[str, Any] | None, members: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """queue 1-7, for the harvest window and its receipt: after "ended", the Aura Lab plots these harvest members
    reach (`harvest_resources`: its deeds; `harvest_all`: every Aura Lab plot of its region). Empty while live."""
    if not is_ended():
        return []
    deeds: set[str] = set()
    regions: set[str] = set()
    for member in members or []:
        if member.get("op") == "harvest_all":
            regions.add(str(member.get("region_uid") or ""))
        elif member.get("op") in (None, "harvest_resources"):
            deeds.update(str(d) for d in member.get("deed_uids") or [])
    return [{**row, "message": AURA_LAB_CHANGE_LINE} for row in aura_lab_deeds(report, deed_uids=deeds, region_uids=regions)]


def note_harvested(deed_uids: Iterable[str], at: float | None = None) -> list[str]:
    """After "ended": the given Aura Lab plots were harvested, so the game has changed their type. They wait for a
    fresh read before any worksite change uses them. Returns the deeds newly marked. Never raises."""
    try:
        if not is_ended():
            return []
        stamp = float(at if at is not None else time.time())
        with _lock:
            record = dict(_read())
            reread = dict(record.get("reread") or {})
            new = [str(d) for d in deed_uids if d and str(d) not in reread]
            if not new:
                return []
            for deed in new:
                reread[deed] = stamp
            record["reread"] = reread
            _save(record)
        return new
    except Exception as exc:  # noqa: BLE001
        logger.warning("aura_lab_state note_harvested failed: %s", type(exc).__name__)
        return []


def reread_pending(deed_uid: Any) -> bool:
    """MERGE SEAM with queue 1-3: True while an Aura Lab plot harvested after the release has not been read again.
    queue 1-3's `is_unknown_structure_row` / `structure_rules` must answer "unknown" for such a plot."""
    return bool(deed_uid) and str(deed_uid) in (_read().get("reread") or {})


def memo_token(deed_uid: Any) -> tuple[str, bool]:
    """What a cached board row depends on here (`ceres/board.py::_plot_row_memo`)."""
    return aura_lab_state(), reread_pending(deed_uid)


def permit_balance_view(balance: dict[str, Any] | None) -> dict[str, Any] | None:
    """queue 1-7: once "ended", the permit reads as ended, whatever the balances say; today it is unchanged."""
    if is_ended():
        return {"value": None, "status": ENDED}
    return balance


# session commands


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m ceres.aura_lab_state", description="Aura Lab worksite: live or ended")
    parser.add_argument("command", choices=("show", "observe-report", "reset"))
    parser.add_argument("report", nargs="?", help="observe-report: a tools/land2_release_check.py --save file")
    parser.add_argument("--root", default=str(Path.home() / ".ceres"), help="the Ceres data root (config.root)")
    parser.add_argument("--apply", action="store_true", help="write; without it nothing changes")
    args = parser.parse_args(argv)
    configure(args.root)
    record = _read()
    if args.command == "show":
        print(json.dumps({"aura_lab_worksite": record["aura_lab_worksite"], "ended_at": record["ended_at"],
                          "ended_by_kind": (record.get("ended_by") or {}).get("kind"),
                          "plots_awaiting_reread": len(record.get("reread") or {})}, indent=1))
        return 0
    if args.command == "observe-report":
        if not args.report:
            parser.error("observe-report needs the saved report")
        evidence = evidence_in_release_report(json.loads(Path(args.report).read_text(encoding="utf-8")))
        if evidence is None:
            print("no building and no blueprint in this report: the Aura Lab worksite stays", record["aura_lab_worksite"])
            return 0
        if not args.apply:
            print(f"would switch to ended ({evidence['kind']}); run again with --apply")
            return 0
        print("switched to ended" if mark_ended(evidence, "release_check") else "already ended")
        return 0
    if not args.apply:
        print(f"would reset from {record['aura_lab_worksite']} to live; run again with --apply")
        return 0
    with _lock:
        _save(_empty())
        _log({"event": "reset", "source": "session", "was": record["aura_lab_worksite"]})
    print("reset to live")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
