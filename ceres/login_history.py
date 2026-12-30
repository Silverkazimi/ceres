"""``python3 -m ceres.login_history`` -- who logged in to this Ceres, and which logins are open.

    python3 -m ceres.login_history                        # the last 90 days
    python3 -m ceres.login_history --since 24h --account alice
    tools/atlas-logins.sh                                 # the same on the production server

It opens the login file read-only and prints account, wallet and times. The file holds no key, signature, address or device name. The names stay in that
file: the hosted server log hides them (logging_setup.py)."""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import auth
from .config import CeresConfig
from .logs import parse_since

WORDS = {"login": "logged in", "logout": "logged out", "logout-all": "logged out everywhere", "replaced": "login replaced by a new one in the same browser", "start": "Ceres started"}


def _time(moment: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(moment))


def report(path: Path, *, since: float = 0.0, account: str = "", now: float | None = None) -> str:
    now = time.time() if now is None else now
    since = max(since, now - auth.HISTORY_SECONDS)
    db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    try:
        try:
            events = db.execute("SELECT at, account, event, wallet FROM login_history WHERE at >= ? ORDER BY at, rowid", (since,)).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            events = []   # a login file from before 1.17.3
        ends = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_ends'").fetchone()   # missing in a file from before 1.17.5
        query = ("SELECT account, issued, last_used, wallet, ends FROM sessions LEFT JOIN session_ends USING (token_hash) ORDER BY last_used DESC" if ends else
                 "SELECT account, issued, last_used, wallet, NULL FROM sessions ORDER BY last_used DESC")
        sessions = [(row[0], auth.Session(*row)) for row in db.execute(query)]
    finally:
        db.close()
    out = ["Logins and logouts"]
    for at, name, event, wallet in events:
        if account and name != account:
            continue
        out.append("  " + " ".join(part for part in (_time(at), name, WORDS.get(event, event), f"with {wallet}" if wallet else "") if part))
    if len(out) == 1:
        out.append("  none")
    out += ["", "Open logins"]
    rows = [(name, item) for name, item in sessions if now <= item.expires and (not account or name == account)]
    for name, item in rows:
        end = f"ends {_time(item.expires)} at the latest"
        out.append(f"  {name} {item.wallet or 'unknown wallet'}  last used {_time(item.last_used)}  {end}")
    if not rows:
        out.append("  none")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m ceres.login_history", description="Who logged in to this Ceres.")
    parser.add_argument("--file", type=Path, default=None, help="login file (default: <root>/auth/sessions.sqlite3)")
    parser.add_argument("--since", default=None, help="window: 30m, 24h, 7d, or an ISO time")
    parser.add_argument("--account", default="", help="only this account")
    args = parser.parse_args(argv)
    path = args.file or Path(CeresConfig().root) / "auth" / "sessions.sqlite3"
    if not path.exists():
        print(f"no login file at {path}", file=sys.stderr)
        return 1
    since = parse_since(args.since, datetime.now(timezone.utc).astimezone())
    print(report(path, since=since.timestamp() if since else 0.0, account=args.account.strip().lower()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
