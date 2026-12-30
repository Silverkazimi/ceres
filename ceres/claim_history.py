"""When did this player last claim SPS rewards, read from public data (maintainer, 29 Dec 2026).

The game shows the claimable amounts (`/players/unclaimed_balances`) only with its own login. The claim itself needs none: it is one Posting-signed
`sm_claim_rewards`, public on Hive, and the game's verdict on it is public too. So the time of the next allowed claim can still be told.
Display and a check before signing only: when the history cannot answer, the claim stays possible and the game decides.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPSConnection

from . import fixture_upstream
from .security import validate_player

PAGE = 1000
CUSTOM_JSON = 1 << 18          # Hive's operation filter: custom_json only, so other traffic does not fill the page
MAX_BYTES = 6_000_000
LOOKUPS = 3                    # refused claims do not count; only the newest few are asked about
BUDGET_SECONDS = 8.0           # for the whole answer: it only fills a timer
OPEN_FOR = timedelta(minutes=10)   # a claim on Hive this young may still get the game's answer


class Unknown(Exception):
    """The history did not reach back far enough, or could not be read."""


class StillOpen(Exception):
    """A claim of the last minutes is on Hive and the game has not answered it yet: another one now could hide its result."""


def read_rows(player: str) -> list:
    connection = fixture_upstream.connection("api.hive.blog") if fixture_upstream.enabled() else HTTPSConnection("api.hive.blog", timeout=5)
    try:
        connection.request("POST", "/", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "condenser_api.get_account_history",
                                                    "params": [player, -1, PAGE, CUSTOM_JSON]}), {"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(MAX_BYTES + 1)
        rows = json.loads(raw).get("result") if response.status == 200 and len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, AttributeError) as exc:
        raise Unknown("history") from exc
    finally:
        connection.close()
    if not isinstance(rows, list):
        raise Unknown("history")
    return rows


def _moment(row) -> datetime:
    return datetime.fromisoformat(row[1]["timestamp"]).replace(tzinfo=timezone.utc)


def accepted(info) -> bool | None:
    """The game's verdict on one claim, as `claim_result` reads it: a refusal can also stand inside `result`. None = no answer yet."""
    if not isinstance(info, dict) or info.get("success") not in (True, False):
        return None
    if info["success"] is False:
        return False
    result = info.get("result")
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    return not (isinstance(result, dict) and result.get("success") is False)


def last_claim(player: str, since: datetime, lookup, *, rows=None) -> datetime | None:
    """The newest claim the game accepted at or after `since`; None = there was none. Raises `Unknown` when neither can be said, `StillOpen` when
    the newest claim has no answer yet."""
    player = validate_player(player)
    late = time.monotonic() + BUDGET_SECONDS
    rows = read_rows(player) if rows is None else rows
    try:
        claims = [(_moment(row), row[1]["trx_id"]) for row in rows
                  if row[1]["op"][0] == "custom_json" and row[1]["op"][1].get("id") == "sm_claim_rewards"
                  and player in (row[1]["op"][1].get("required_posting_auths") or []) and _moment(row) >= since]
        reaches = bool(rows) and (_moment(rows[0]) <= since or rows[0][0] == 0)
    except (TypeError, KeyError, IndexError, ValueError, AttributeError) as exc:
        raise Unknown("malformed history") from exc
    claims.sort(reverse=True)
    for when, tx in claims[:LOOKUPS]:
        if time.monotonic() >= late:
            raise Unknown("no time left")
        verdict = accepted(lookup(tx))
        if verdict is None:
            if datetime.now(timezone.utc) - when < OPEN_FOR:
                raise StillOpen(tx)
            raise Unknown("a claim the game has not answered")
        if verdict:
            return when
    if not reaches or len(claims) > LOOKUPS:
        raise Unknown("the history does not reach back far enough")
    return None
