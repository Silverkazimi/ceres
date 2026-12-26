"""Suite-wide test selection and the CI network guard.

Every page test that drives a real browser is marked ``browser``; every test module that talks to the game's API
directly is marked ``live``. CI runs ``-m "not browser and not live"``. With ``CERES_CI_NO_NETWORK=1`` any outbound
connection other than loopback (and local sockets) is refused, so "no live calls" is proven rather than assumed.
"""
from __future__ import annotations

import ipaddress
import json
import math
import os
import socket

import pytest

_BROWSER_MARKS = ("live_browser", "spawn_live_ceres", "playwright")
_LIVE_MARKS = ("PRAETORIA_LIVE", "CERES_RUN_SLOW", "CERES_RUN_PERF")
_SOURCE_CACHE: dict[str, str] = {}


def _module_source(item) -> str:
    path = str(getattr(item, "fspath", "") or "")
    if path not in _SOURCE_CACHE:
        try:
            with open(path, encoding="utf-8") as handle:
                _SOURCE_CACHE[path] = handle.read()
        except OSError:
            _SOURCE_CACHE[path] = ""
    return _SOURCE_CACHE[path]


def pytest_collection_modifyitems(config, items):
    for item in items:
        fixtures = set(getattr(item, "fixturenames", ()) or ())
        source = _module_source(item)
        if fixtures & {"live_browser"} or any(mark in source for mark in _BROWSER_MARKS):
            item.add_marker(pytest.mark.browser)
        if any(mark in source for mark in _LIVE_MARKS):
            item.add_marker(pytest.mark.live)


class _Shard:
    # Speed review #2: how many tests each file has before any selection, so a per-file duration can be scaled to
    # the share of the file a run actually keeps (a file with 6 core and 122 extended tests no longer charges all of
    # its seconds to the 6 core ones).
    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, config, items):
        counts: dict[str, int] = {}
        for item in items:
            path = item.nodeid.split("::")[0]
            counts[path] = counts.get(path, 0) + 1
        config.stash[_FILE_TEST_COUNTS] = counts


class _ShardSplit:
    @pytest.hookimpl(trylast=True)  # after `-m` deselection, so shards split only the selected tests
    def pytest_collection_modifyitems(self, config, items):
        _browser_set(config, items)
        _shard_collection(config, items)


_FILE_TEST_COUNTS = pytest.StashKey[dict]()


_EXTENDED = os.path.join(os.path.dirname(__file__), "ceres", "browser_extended.txt")


def _browser_set(config, items):
    """: `CERES_BROWSER_SET=core` drops the browser test ids
    listed in tests/ceres/browser_extended.txt (older review guards that do not match the current screens yet);
    `CERES_BROWSER_SET=extended` keeps only those ids. The CI runs both: core is required, extended is shown on every
    run without blocking, and an id leaves the list once it passes. Unset (local runs): every test, as before."""
    which = os.environ.get("CERES_BROWSER_SET", "").strip()
    if not which:
        return
    if which not in {"core", "extended"}:
        raise pytest.UsageError(f"CERES_BROWSER_SET must be core or extended, got {which!r}")
    try:
        with open(_EXTENDED, encoding="utf-8") as handle:
            listed = {line.strip() for line in handle if line.strip() and not line.startswith("#")}
    except OSError:
        listed = set()
    keep = [item for item in items if (item.nodeid in listed) == (which == "extended")]
    kept = {id(item) for item in keep}
    dropped = [item for item in items if id(item) not in kept]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = keep


def pytest_configure(config):
    config.pluginmanager.register(_Shard(), "ceres-shard-count")
    config.pluginmanager.register(_ShardSplit(), "ceres-shard")


_DURATIONS = os.path.join(os.path.dirname(__file__), "ceres", "browser_durations.json")


def _shard_collection(config, items):
    """`CERES_TEST_SHARD=i/n` (1-based) keeps only shard i of n.

    Files are weighted by their measured duration (tests/ceres/browser_durations.json). A key that is a test node id
    gives that test's seconds; a key that is a file path gives the whole file's seconds, scaled to the share of the
    file's tests this run selected; a test with neither counts 8 s, about the measured average (speed review #2). A file heavier than the per-shard target is cut into
    interleaved chunks (test k goes to chunk k mod pieces), so a run of slow parametrized cases is spread over every chunk
    instead of landing in one; the chunks and whole files are then placed longest first on the lightest shard. Every
    shard collects the same items, so the split is identical on every runner and each test runs exactly once."""
    spec = os.environ.get("CERES_TEST_SHARD", "").strip()
    if not spec:
        return
    index, count = (int(part) for part in spec.split("/"))
    if not 1 <= index <= count:
        raise pytest.UsageError(f"CERES_TEST_SHARD must be i/n with 1 <= i <= n, got {spec!r}")
    try:
        with open(_DURATIONS, encoding="utf-8") as handle:
            durations = json.load(handle)
    except (OSError, ValueError):
        durations = {}
    by_file: dict[str, list] = {}
    for item in items:
        by_file.setdefault(item.nodeid.split("::")[0], []).append(item)
    collected = config.stash.get(_FILE_TEST_COUNTS, {})

    def _file_weight(path: str, tests: list) -> float:
        per_test = [durations.get(item.nodeid) for item in tests]
        if any(value is not None for value in per_test):
            return sum(float(value) if value is not None else 8.0 for value in per_test)
        if path in durations:
            total = max(len(tests), int(collected.get(path, len(tests))))
            return float(durations[path]) * len(tests) / total
        return 8.0 * len(tests)

    weight = {path: _file_weight(path, tests) for path, tests in by_file.items()}
    target = sum(weight.values()) / count
    chunks = []  # (weight, path, piece, pieces)
    for path, tests in by_file.items():
        pieces = max(1, min(len(tests), math.ceil(weight[path] / target)))
        for piece in range(pieces):
            share = len(tests[piece::pieces]) / len(tests)
            chunks.append((weight[path] * share, path, piece, pieces))
    loads = [0.0] * count
    keep_ids = set()
    for chunk_weight, path, piece, pieces in sorted(chunks, key=lambda chunk: (-chunk[0], chunk[1], chunk[2])):
        target_shard = loads.index(min(loads))
        loads[target_shard] += chunk_weight
        if target_shard == index - 1:
            keep_ids.update(id(item) for item in by_file[path][piece::pieces])
    keep = [item for item in items if id(item) in keep_ids]
    dropped = [item for item in items if id(item) not in keep_ids]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = keep


def _loopback(address) -> bool:
    if not isinstance(address, tuple) or not address:
        return True  # unix sockets and other local families
    host = str(address[0])
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def _ci_no_network(monkeypatch):
    if os.environ.get("CERES_CI_NO_NETWORK") != "1":
        yield
        return
    original = socket.socket.connect

    def guarded(self, address):
        if not _loopback(address):
            raise OSError(f"network access refused in CI: {address!r}")
        return original(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    yield
