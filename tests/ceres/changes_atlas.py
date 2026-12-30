"""The shared staged changes for browser tests: the real store and signing rights (ceres/changes_store.py, ceres/signing_rights.py) over a folder of the test's
own, answered inside Playwright. Nothing leaves the machine; the look on Hive finds nothing. One `ChangesAtlas` given to two contexts is two devices."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from ceres import changes_store, signing_rights

PATHS = ("changes", "changes/import", "signing")


class ChangesAtlas:
    def __init__(self, account: str = ""):
        self._folder = tempfile.TemporaryDirectory(prefix="ceres-changes-")
        self.root = Path(self._folder.name)
        self.account = account.lower()
        self.down = False
        self.ended = False   # the login of the asking page is over
        self._steps = 0

    def install(self, target) -> None:
        for path in PATHS:
            target.route(f"**/api/me/{path}", self._answer)
        target.route("**/api/confirm/intent*", self._begin)

    async def install_async(self, target) -> None:
        for path in PATHS:
            await target.route(f"**/api/me/{path}", self._answer_async)
        await target.route("**/api/confirm/intent*", self._begin_async)

    def saved(self, account: str) -> dict[str, dict]:
        return {item["id"]: item for item in changes_store.read(self.root, account.lower())[0]["changes"]}

    def put(self, account: str, change_id: str, data: dict | None) -> None:
        """Another device stages, changes (or with None removes) this."""
        self._steps += 1
        version = self.saved(account).get(change_id, {"version": 0})["version"]
        step = {"op_id": f"other-device-{self._steps:06d}", "id": change_id, "version": version, "type": "remove" if data is None else "set"}
        changes_store.apply_ops(self.root, account.lower(), [step if data is None else {**step, "data": data}])

    def ids(self, account: str) -> list[str]:
        return sorted(self.saved(account))

    def _account(self, request) -> str:
        """The page's own login says who asks; a real server reads it from the session."""
        if self.account:
            return self.account
        query = urlsplit(request.frame.url).query
        return next((part[7:].lower() for part in query.split("&") if part.startswith("player=")), "alice")

    def _reply(self, request) -> dict | None:
        """What the production server answers (the arguments of `route.fulfill`), or None when it cannot be reached."""
        if self.down:
            return None
        if self.ended:
            return {"status": 401, "json": {"detail": "sign in required"}}
        account, path = self._account(request), urlsplit(request.url).path
        body = json.loads(request.post_data or "{}") if request.method != "GET" else {}
        try:
            if path.endswith("/import"):
                report, view, tag = changes_store.import_record(self.root, account, body.get("name"), body.get("raw"), synced=body.get("synced") is True)
                view = {**view, "report": report}
            elif path.endswith("/signing") and body.get("action") == "look":
                view, tag = changes_store.read(self.root, account)
            elif path.endswith("/signing"):
                answer, view, tag = signing_rights.act(self.root, account, body)
                view = {**view, "answer": answer}
            elif request.method == "PATCH":
                view, tag = changes_store.apply_ops(self.root, account, body.get("ops"))
            else:
                view, tag = changes_store.read(self.root, account)
                if request.headers.get("if-none-match") == tag:
                    return {"status": 304, "headers": {"ETag": tag}}
            return {"status": 200, "headers": {"ETag": tag}, "json": view}
        except changes_store.ChangeRefusal as refusal:
            view, tag = changes_store.read(self.root, account)
            return {"status": refusal.status, "headers": {"ETag": tag}, "json": {"detail": str(refusal), "code": refusal.code,
                                                                                 "change_id": refusal.change_id, "current": view}}

    def _start(self, request) -> tuple[dict | None, dict]:
        """The start of a signing is checked against the rights kept here. The Ceres under test does not have them, so it hears that there is none."""
        body = json.loads(request.post_data or "{}")
        refusal = signing_rights.check_begin(self.root, self._account(request), body.get("staged"), body.get("operations")) if body.get("event") == "begin" else None
        return {"status": 409, "json": {"detail": refusal}} if refusal else None, {"post_data": {**body, "staged": "none"}}

    def _begin(self, route) -> None:
        refusal, changed = self._start(route.request)
        route.fulfill(**refusal) if refusal else route.fallback(**changed)

    async def _begin_async(self, route) -> None:
        refusal, changed = self._start(route.request)
        await (route.fulfill(**refusal) if refusal else route.fallback(**changed))

    def _answer(self, route) -> None:
        reply = self._reply(route.request)
        route.fulfill(**reply) if reply else route.abort()

    async def _answer_async(self, route) -> None:
        reply = self._reply(route.request)
        await (route.fulfill(**reply) if reply else route.abort())
