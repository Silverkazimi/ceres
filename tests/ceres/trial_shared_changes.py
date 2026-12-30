"""A local copy of Ceres to try the shared staged changes by hand: recorded sample data, a pretend wallet and a pretend Hive. NOT for a real account.

    python3 -m tests.ceres.trial_shared_changes --port 27480

The server refuses every connection beyond this computer (tests/ceres/offline_server.py) and the page's own calls to Hive and the game are answered here, so
nothing can be signed, sent or spent. The login accepts the pretend wallet instead of a real signature, which is why this lives in tests/ and starts only on
loopback. Two browsers (or a normal and a private window) are two devices. Data: ~/.cache/ceres-trial-shared-changes, `--fresh` starts empty.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
SETS = ROOT / "tests/fixtures/upstream"
WALLET = r"""(() => {
  const own = location.origin, real = window.fetch.bind(window);
  // Everything the page would ask Hive or the game goes to this copy's recorded data.
  window.fetch = async (input, init = {}) => {
    const url = new URL(typeof input === 'string' ? input : input.url, own);
    if (url.origin === own) return real(input, init);
    return real('/trial/upstream', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: init.signal,
      body: JSON.stringify({ url: url.href, method: init.method || 'GET', body: typeof init.body === 'string' ? init.body : null }) });
  };
  if (!window.isSecureContext) console.warn('Open the trial on localhost');
  let open = null;
  const ask = (title, detail, approve, done) => {
    if (open) { done({ success: false, error: 'busy', message: 'The pretend wallet is already open.' }); return; }
    open = document.createElement('dialog');
    open.style.cssText = 'margin:1rem 1rem auto auto;padding:1rem;max-width:24rem;border:3px dashed #d79a35;border-radius:.6rem;background:#fff;color:#111;font:16px system-ui';
    const add = (tag, text, style = '') => { const node = document.createElement(tag); node.textContent = text; node.style.cssText = style; open.append(node); return node; };
    add('strong', 'Pretend wallet (nothing is real)', 'display:block;color:#a35b00');
    add('p', title, 'margin:.5rem 0;font-weight:700');
    add('pre', detail, 'max-height:12rem;overflow:auto;white-space:pre-wrap;font-size:12px;background:#f3f3f3;padding:.5rem');
    const finish = answer => { open.remove(); open = null; if (answer) done(answer); };
    const button = (text, action) => { const node = add('button', text, 'margin:.25rem .5rem 0 0;padding:.5rem 1rem;font-size:16px'); node.onclick = action; };
    button('Approve', async () => finish(await approve()));
    button('Decline', () => finish({ success: false, error: 'user_cancel', message: 'Request was canceled by the user.' }));
    for (const type of ['click', 'pointerdown', 'mousedown', 'keydown']) open.addEventListener(type, event => event.stopPropagation());
    document.body.append(open);
    open.addEventListener('cancel', event => event.preventDefault());
    open.showModal();
  };
  const signature = () => '20' + [...crypto.getRandomValues(new Uint8Array(64))].map(n => n.toString(16).padStart(2, '0')).join('');
  const show = operations => operations.map(([kind, body]) => `${body.id || kind}\n${body.json || JSON.stringify(body)}`).join('\n\n');
  window.hive_keychain = {
    requestHandshake: done => done?.(),
    requestSignBuffer: (account, message, key, done) => ask(`Log in as ${account}?`, message, async () => ({ success: true, result: signature() }), done),
    requestSignTx: (account, transaction, key, done) => ask(`Sign with ${key} key as ${account}?`, show(transaction.operations),
      async () => ({ success: true, result: { ...transaction, signatures: [signature()] } }), done),
    requestBroadcast: (account, operations, key, done) => ask(`Sign and send with ${key} key as ${account}?`, show(operations), async () => {
      const answer = await (await real('/trial/send', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ operations }) })).json();
      return { success: true, result: { id: answer.id, tx_id: answer.id } }; }, done),
  };
  addEventListener('DOMContentLoaded', () => {
    const note = document.createElement('div');
    note.textContent = 'TRIAL COPY: sample data, pretend wallet. Nothing is real.';
    note.style.cssText = 'position:fixed;inset:auto auto 0 0;z-index:99999;padding:.25rem .6rem;background:#d79a35;color:#111;font:600 13px system-ui;pointer-events:none';
    document.body.append(note);
  });
})();"""


class PretendHive:
    """One small chain for all browsers of the trial. Every sent transaction is in a block three seconds later and the game accepts it."""

    def __init__(self, path: Path):
        self.path = path
        self.sent = json.loads(path.read_text()) if path.is_file() else {}

    def send(self, operations, tx_id: str | None = None) -> str:
        tx_id = tx_id or hashlib.sha1(os.urandom(20)).hexdigest()
        self.sent.setdefault(tx_id, {"operations": operations, "at": time.time()})
        self.path.write_text(json.dumps(self.sent))
        return tx_id

    def included(self, tx_id) -> dict | None:
        row = self.sent.get(tx_id)
        return row if row and time.time() - row["at"] >= 3 else None

    def rpc(self, call: dict) -> dict:
        method, params, now = call.get("method", ""), call.get("params"), time.time()
        block = 90_000_000 + int(now // 3) % 9_000_000
        if method.endswith("get_dynamic_global_properties"):
            return {"result": {"time": datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "head_block_number": block,
                               "head_block_id": f"{block:08x}" + "ab" * 16, "last_irreversible_block_num": block - 20}}
        if method.endswith("broadcast_transaction"):
            transaction = params[0]
            self.send(transaction["operations"], transaction_id(transaction))
            self.sent[transaction_id(transaction)]["transaction"] = transaction
            self.path.write_text(json.dumps(self.sent))
            return {"result": {}}
        if method.endswith("find_transaction"):
            tx_id = params["transaction_id"]
            return {"result": {"status": "within_irreversible_block" if self.included(tx_id) else "within_mempool" if tx_id in self.sent else "unknown"}}
        if method.endswith("get_transaction"):
            row = self.included(params[0])
            if row:
                return {"result": {**(row.get("transaction") or {"operations": row["operations"]}), "transaction_id": params[0], "block_num": block - 1}}
        return {"error": {"code": -32003, "message": "Unknown transaction or call in the trial copy"}}


def transaction_id(transaction: dict) -> str:
    """The Hive id: the first 20 bytes of SHA-256 over the binary transaction (custom_json only, as Ceres signs)."""
    def number(value: int) -> bytes:
        out = bytearray()
        while value > 127:
            out.append(value & 127 | 128)
            value >>= 7
        return bytes([*out, value])

    def text(value: str) -> bytes:
        raw = value.encode()
        return number(len(raw)) + raw
    stamp = int(datetime.strptime(transaction["expiration"], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
    data = transaction["ref_block_num"].to_bytes(2, "little") + transaction["ref_block_prefix"].to_bytes(4, "little") + stamp.to_bytes(4, "little")
    data += number(len(transaction["operations"]))
    for _kind, body in transaction["operations"]:
        data += number(18)
        for field in ("required_auths", "required_posting_auths"):
            data += number(len(body[field])) + b"".join(text(name) for name in body[field])
        data += text(body["id"]) + text(body["json"])
    return hashlib.sha256(data + number(0)).hexdigest()[:40]


def wrap(create_app, home: Path, fixture: Path):
    from fastapi import Request
    from fastapi.responses import JSONResponse, Response

    from ceres import auth, fixture_upstream
    recorded = fixture_upstream.FixtureSet.lookup

    demo = fixture / "vapi.splinterlands.com" / "GET"
    names = {str(deed["plot_id"]): f"9{deed['region_number']:02d}{deed['tract_number']}{deed['plot_number']:02d}"
             for deed in json.loads((demo / "account-000.json").read_text())["body"]["data"]["deeds"]} if fixture.name == "land199-demo" else {}

    def lookup(self, method, host, target, body):   # the building samples were recorded before the deed read got its `status`, and name a plot by its place
        if self.root.name == "land199-demo":
            target = target.replace("status=collection&", "")
            head, _slash, number = target.rpartition("/")
            if head == "/land/deeds":
                target = f"{head}/{names.get(number, number)}"
        return recorded(self, method, host, target, body)
    fixture_upstream.FixtureSet.lookup = lookup
    fixtures, hive = fixture_upstream.FixtureSet(fixture), PretendHive(home / "pretend-hive.json")
    auth.authority_satisfied = lambda *_args, **_kwargs: True   # the pretend wallet has no key

    def create(config):
        app = create_app(config)
        app.state.authority_reader = lambda _account: {"posting": {}, "delegates": {}}

        @app.middleware("http")
        async def trial(request: Request, call_next):
            path = request.url.path
            if path == "/trial/wallet.js":
                return Response(WALLET, media_type="text/javascript", headers={"Cache-Control": "no-store"})
            if path == "/trial/send":
                return JSONResponse({"id": hive.send((await request.json())["operations"])})
            if path == "/trial/upstream":
                wanted = await request.json()
                url, body = urlsplit(wanted["url"]), wanted.get("body")
                call = json.loads(body) if body and body.lstrip().startswith("{") else {}
                if "jsonrpc" in call:
                    answer = hive.rpc(call)
                    return JSONResponse({"jsonrpc": "2.0", "id": call.get("id"), **answer})
                status, headers, data = fixtures.lookup(wanted["method"], url.hostname or "", (url.path or "/") + (f"?{url.query}" if url.query else ""),
                                                        body.encode() if body else None)
                return Response(data, status_code=status, media_type=headers.get("Content-Type", "application/json"))
            if path in ("/api/op-verify", "/api/op-inclusion") and request.method == "POST":
                tx_id = (json.loads(await request.body() or b"{}") or {}).get("tx_id")
                row = hive.included(tx_id)
                if path.endswith("inclusion"):
                    return JSONResponse({"included": True if row else None, "block_num": 90_000_000 if row else None})
                evidence = {"trx_id": tx_id, "block_num": 90_000_000, "reason_kind": None if row else "not_found"}
                return JSONResponse({"state": "domain-confirmed" if row else "chain_absent", "tx_id": tx_id,
                                     "chain": {"verified": bool(row), "status": "confirmed" if row else "absent", "evidence": evidence},
                                     "game": {"state": "success" if row else "pending", "evidence": {}}})
            request.scope["headers"] = [(key, value) for key, value in request.scope["headers"] if key != b"accept-encoding"]   # plain text, so the wallet can be added
            response = await call_next(request)
            if response.headers.get("content-type", "").startswith("text/html"):
                html = b"".join([part async for part in response.body_iterator]).decode()
                headers = {key: value for key, value in response.headers.items() if key not in ("content-length", "etag", "content-security-policy")}
                return Response(html.replace("<head>", '<head><script src="/trial/wallet.js"></script>', 1), status_code=response.status_code, headers=headers)
            return response
        return app
    return create


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=27480)
    parser.add_argument("--set", default="land199-demo", choices=sorted(item.name for item in SETS.iterdir() if item.is_dir()))
    parser.add_argument("--player", default="sample01")
    parser.add_argument("--fresh", action="store_true", help="forget what was staged in earlier trials")
    args = parser.parse_args()
    home = Path.home() / ".cache" / "ceres-trial-shared-changes"
    if args.fresh:
        shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True, exist_ok=True)
    packages = [item for item in sys.path if item]   # a private HOME hides the user's own packages
    os.environ.update({"HOME": str(home), "TMPDIR": str(home), "CERES_TEST_LOG_DIR": str(home / "logs"), "CERES_FIXTURE_UPSTREAM": str(SETS / args.set),
                       "PRAETORIA_CACHE_DIR": str(home / "cache"), "CERES_NO_STORED_DATA_CLEANUP": "1", "CERES_CAPTURE_IN_PROCESS": "1",
                       "CERES_CLIENT_LIMITS": "off", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join(packages)})
    os.environ.pop("CERES_ACCOUNT_HOME", None)   # never the real the production server
    from ceres import app as ceres_app

    from tests.ceres import offline_server
    ceres_app.create_app = wrap(ceres_app.create_app, home, SETS / args.set)
    sys.argv = ["ceres", "--host", "127.0.0.1", "--port", str(args.port), "--no-reload-watch", "--player", args.player]
    print(f"Open http://localhost:{args.port}/?player={args.player}", flush=True)
    offline_server.main()


if __name__ == "__main__":
    main()
