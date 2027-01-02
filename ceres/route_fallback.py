"""A second address for the same Ceres, offered by the browser itself when the usual one does not answer.

A hosting provider can drop a visitor's IPv4 traffic before it reaches the server; the page then never loads, so the server cannot help.
With CERES_SECOND_ADDRESS set, each page leaves a small service worker in the browser. It looks at page loads only, never at data, logins or
signatures, and stores nothing. If a page load fails or takes too long, it shows a page that links to the same view on the second address.
Without the setting no page registers it, and a worker left from earlier removes itself.
"""
from __future__ import annotations

import json
import os
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import Response

from .request_limits import LOOPBACK_HOSTS

_REMOVE = """self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.registration.unregister()));
"""

_WORKER = r"""const SECOND = __SECOND__;
const WAIT_MS = 10000;
const RETRY_WAIT_MS = 60000; // a slow connection that tries again gets its time
let offeredAt = -Infinity;
const CHECK_MS = 8000;
const esc = text => text.replace(/[&<>"']/g, char => `&#${char.charCodeAt(0)};`);
const within = (ms, promise) => {
  let timer;
  return Promise.race([promise, new Promise((_, fail) => { timer = setTimeout(() => fail(new Error('timeout')), ms); })]).finally(() => clearTimeout(timer));
};
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.mode !== 'navigate' || request.method !== 'GET' || new URL(request.url).origin !== self.location.origin) return;
  event.respondWith(within(Date.now() - offeredAt < 300000 ? RETRY_WAIT_MS : WAIT_MS, fetch(request)).catch(() => fallback(new URL(request.url))));
});
async function fallback(url) {
  offeredAt = Date.now();
  const reachable = await within(CHECK_MS, fetch(`${SECOND}/api/health`, { mode: 'no-cors', cache: 'no-store', credentials: 'omit' })).then(() => true, () => false);
  const view = url.pathname + url.search;
  const body = reachable
    ? `<h1>Ceres is running, but this address doesn't answer on your connection</h1>
       <p>The same Ceres is reachable on a second address. You log in there separately. If you just signed something, check it there before you sign it again.</p>
       <p><a class="main" href="${esc(SECOND + view)}">Open Ceres on the second address</a></p>
       <p><a href="${esc(url.href)}">Try the usual address again</a></p>`
    : `<h1>Ceres can't be reached</h1>
       <p>Neither address answers. Check your internet connection, then try again.</p>
       <p><a class="main" href="${esc(url.href)}">Try again</a></p>`;
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Ceres</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d0b18;color:#eceaf6;font:17px/1.5 system-ui,sans-serif}main{max-width:34rem;padding:24px;text-align:center}h1{font-size:1.5rem;line-height:1.3}a{color:#c9b8ff}.main{display:inline-block;padding:12px 20px;border-radius:10px;background:#5b3fb5;color:#fff;text-decoration:none;font-weight:600}</style></head><body><main>${body}</main></body></html>`,
  { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" } });
}
"""

_TAG = '<script src="/static/route-fallback-register.js" data-second="{}" defer></script>\n</body>'


def second_address() -> str | None:
    """The configured origin, or None. Only a bare https origin counts; http is accepted for this computer alone (tests)."""
    value = os.environ.get("CERES_SECOND_ADDRESS", "").strip().rstrip("/")
    try:
        parts = urlsplit(value)
        host, _port = parts.hostname, parts.port
    except ValueError:
        return None
    if not host or value != f"{parts.scheme}://{parts.netloc}" or "@" in parts.netloc or any(char in value for char in "\"'<>& \\"):
        return None
    return value if parts.scheme == "https" or (parts.scheme == "http" and host in LOOPBACK_HOSTS) else None


def with_route_fallback(html: str) -> str:
    second = second_address()
    return html.replace("</body>", _TAG.format(second), 1) if second else html


def register_route_fallback(app: FastAPI) -> None:
    @app.get("/route-fallback.js", include_in_schema=False)
    def route_fallback(request: Request) -> Response:
        second = second_address()
        source = _WORKER.replace("__SECOND__", json.dumps(second)) if second else _REMOVE
        return Response(source, media_type="text/javascript", headers={"Cache-Control": "no-cache, must-revalidate"})
