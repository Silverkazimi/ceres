""": the optional Posting-key login (off-chain proof of account ownership).

A player who wants their routing setup and staged changes kept in a server space proves they own the account by signing ONE harmless text with a Posting
key (Hive Keychain `requestSignBuffer` / HiveAuth challenge). It is not a transaction: nothing is broadcast and nothing is paid. The server checks the
signature against the account's CURRENT Posting authority read from a Hive node (one by-account read), then issues a session token.

Pure functions, the pending challenges (memory only) and the sessions (one small SQLite file, so a restart or a deploy ends no HiveAuth login). No network here
(the Hive read and the HTTP routes live elsewhere).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ecdsa import SECP256k1, BadSignatureError, VerifyingKey
from ecdsa.util import sigdecode_string

logger = logging.getLogger("ceres.auth")

CHALLENGE_TTL_SECONDS = 300
MAX_PENDING_CHALLENGES = 10_000
MAX_ATTEMPTS = 5
SESSION_MAX_SECONDS = 24 * 3600   # maintainer, 29 Dec 2026 ("only for 1 day, NEVER for 30 days"; replaces IN-1292): fixed from the login, no visit extends it
SESSION_MIN_SECONDS = 60
PAGE_IDLE_SECONDS = 20 * 60   # a login that lives in one page (Keychain): the page ends it after 10 idle minutes; this ends one whose page is gone
HANDOVER_SECONDS = 20   # a Keychain login moves to the next Ceres page of its tab: that page must pick it up within this time
SESSION_TOUCH_SECONDS = 300   # `last_used` is written at most this often per session
MAX_SESSIONS = 200_000
MAX_SESSIONS_PER_ACCOUNT = 20   # the least recently used one makes room, so one account can never fill the table
WALLETS = ("keychain", "hiveauth")
HISTORY_SECONDS = 90 * 24 * 3600   # how long the login history is kept
MAX_SIGNATURES = 8
MAX_AUTHORITY_ENTRIES = 40
PURPOSES = ("login", "delete-all")

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {char: index for index, char in enumerate(_B58)}


class AuthError(Exception):
    """A refused proof; the text is safe to show (never a key, signature or nonce)."""


# keys and signatures

def b58decode(text: str) -> bytes:
    number = 0
    for char in text:
        if char not in _B58_INDEX:
            raise AuthError("invalid public key")
        number = number * 58 + _B58_INDEX[char]
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    pad = len(text) - len(text.lstrip("1"))
    return b"\x00" * pad + body


def parse_public_key(text: Any) -> bytes | None:
    """`STM...` (33-byte compressed key + 4 checksum bytes, base58) -> the 33 key bytes, or None for anything else. The key comes from the chain node
    (the trusted source of the authority), so only its shape and curve membership are checked here."""
    if not isinstance(text, str) or not text.startswith("STM") or len(text) > 60:
        return None
    try:
        payload = b58decode(text[3:])
    except AuthError:
        return None
    if len(payload) != 37 or payload[0] not in (2, 3):
        return None
    key = payload[:33]
    try:
        VerifyingKey.from_string(key, curve=SECP256k1)
    except Exception:  # noqa: BLE001 -- a point that is not on the curve
        return None
    return key


def verify_signature(message: bytes, signature_hex: Any, key: bytes) -> bool:
    """One Hive compact signature (65 bytes: header, r, s) over SHA-256(message), checked against one public key. Never raises."""
    if not isinstance(signature_hex, str) or len(signature_hex) != 130:
        return False
    try:
        raw = bytes.fromhex(signature_hex)
    except ValueError:
        return False
    if not 27 <= raw[0] <= 34:  # compact-signature header: 27 + recovery id (+4 compressed)
        return False
    try:
        verifier = VerifyingKey.from_string(key, curve=SECP256k1)
        return bool(verifier.verify_digest(raw[1:], hashlib.sha256(message).digest(), sigdecode=sigdecode_string))
    except (BadSignatureError, ValueError, AssertionError):
        return False
    except Exception:  # noqa: BLE001 -- malformed numbers must never become a 500 or an accept
        return False


def _authority(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    threshold = value.get("weight_threshold")
    keys, delegates = value.get("key_auths"), value.get("account_auths")
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 1:
        return None
    if not isinstance(keys, list) or not isinstance(delegates, list) or len(keys) > MAX_AUTHORITY_ENTRIES or len(delegates) > MAX_AUTHORITY_ENTRIES:
        return None
    return {"threshold": threshold, "keys": keys, "delegates": delegates}


def direct_weight(message: bytes, signatures: list[str], authority: dict) -> int:
    """Sum of the weights of the DIRECT keys of an authority that produced a valid signature (each key counted once)."""
    info = _authority(authority)
    if info is None:
        return 0
    seen: set[str] = set()
    total = 0
    for entry in info["keys"]:
        if not (isinstance(entry, (list, tuple)) and len(entry) == 2) or entry[0] in seen:
            continue
        key_text, weight = entry
        if isinstance(weight, bool) or not isinstance(weight, int) or weight < 1:
            continue
        key = parse_public_key(key_text)
        if key is not None and any(verify_signature(message, signature, key) for signature in signatures):
            seen.add(key_text)
            total += weight
    return total


def authority_satisfied(message: bytes, signatures: Any, authority: Any, delegate_authorities: dict[str, Any] | None = None) -> bool:
    """True when the signatures carry at least the Posting authority's weight threshold. Multi-key accounts need the signatures of enough keys;
    an account that delegated its Posting authority (`account_auths`) is satisfied through the delegate's own keys (one level, as read by the caller).
    A key of any other role (Active, Owner, Memo) is never part of the authority that is passed in."""
    if not isinstance(signatures, list) or not signatures or len(signatures) > MAX_SIGNATURES:
        return False
    info = _authority(authority)
    if info is None:
        return False
    weight = direct_weight(message, signatures, authority)
    for entry in info["delegates"]:
        if not (isinstance(entry, (list, tuple)) and len(entry) == 2):
            continue
        name, delegate_weight = entry
        delegate = (delegate_authorities or {}).get(name)
        delegate_info = _authority(delegate)
        if delegate_info is None or isinstance(delegate_weight, bool) or not isinstance(delegate_weight, int) or delegate_weight < 1:
            continue
        if direct_weight(message, signatures, delegate) >= delegate_info["threshold"]:
            weight += delegate_weight
    return weight >= info["threshold"]


# challenges

def _clock(moment: float) -> str:
    """One normalised, human-readable time: `2026-10-02 06:59 UTC`."""
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(moment))


def challenge_message(*, purpose: str, account: str, audience: str, challenge_id: str, expires: float, binding: str, scope: str = "") -> str:
    """The exact text the wallet shows and signs: short, readable, ASCII. The server rebuilds it and never trusts a client copy. The challenge id is the
    one-time random value (144 bits); the first characters of the browser binding tie it to the tab that asked."""
    headline = "Ceres sign-in" if purpose == "login" else "Ceres: delete all my saved data"
    # ONE line, no \n or \r. The Hive Keychain phone app injects the text into a single-quoted JavaScript string; a raw line break is a syntax
    # error there, so the app froze after the maintainer chose a session length and never answered.
    parts = [headline, f"Account: {account}", f"Site: {audience}", f"Valid until: {_clock(expires)}", f"Ref: {challenge_id} / {binding[:8]}"]
    if scope:
        parts.append(f"Scope: {scope}")
    parts.append("Only signs you in to your saved Ceres settings. It sends no transaction and costs nothing." if purpose == "login"
                 else "Confirms deleting your saved Ceres data. It sends no transaction and costs nothing.")
    return " | ".join(parts)


@dataclass
class Challenge:
    challenge_id: str
    account: str
    purpose: str
    audience: str
    binding: str
    scope: str
    message: str
    expires: float
    attempts: int = 0


class Challenges:
    """Pending challenges, in memory only (a restart forgets them). Each one is used at most once and has a small attempt budget."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, Challenge] = {}

    def issue(self, *, account: str, purpose: str, audience: str, binding: str, scope: str = "", now: float | None = None) -> Challenge:
        if purpose not in PURPOSES:
            raise AuthError("unknown purpose")
        if len(binding) != 64 or any(char not in "0123456789abcdef" for char in binding):
            raise AuthError("invalid browser binding")
        now = time.time() if now is None else now
        with self._lock:
            for key in [k for k, item in self._items.items() if item.expires <= now]:
                del self._items[key]
            if len(self._items) >= MAX_PENDING_CHALLENGES:
                raise AuthError("too many pending logins; try again shortly")
            challenge_id = secrets.token_urlsafe(18)
            expires = now + CHALLENGE_TTL_SECONDS
            message = challenge_message(purpose=purpose, account=account, audience=audience, challenge_id=challenge_id, expires=expires, binding=binding, scope=scope)
            item = Challenge(challenge_id, account, purpose, audience, binding, scope, message, expires)
            self._items[challenge_id] = item
            return item

    def take(self, challenge_id: Any, verifier: Any, now: float | None = None) -> Challenge:
        """Fetch a pending challenge for ONE verification attempt: it must exist, be fresh and match the browser verifier. A challenge is removed when it is
        consumed (`consume`) or when its attempts are used up."""
        now = time.time() if now is None else now
        if not isinstance(challenge_id, str) or not isinstance(verifier, str) or not 16 <= len(verifier) <= 200:
            raise AuthError("invalid login request")
        with self._lock:
            item = self._items.get(challenge_id)
            if item is None or item.expires <= now:
                self._items.pop(challenge_id, None)
                raise AuthError("this login has expired; start again")
            if not hmac.compare_digest(hashlib.sha256(verifier.encode("utf-8")).hexdigest(), item.binding):
                item.attempts += 1
                if item.attempts >= MAX_ATTEMPTS:
                    del self._items[challenge_id]
                raise AuthError("this login belongs to another browser")
            item.attempts += 1
            if item.attempts > MAX_ATTEMPTS:
                del self._items[challenge_id]
                raise AuthError("too many attempts; start again")
            return item

    def consume(self, challenge_id: str) -> bool:
        """Remove a challenge after a successful proof; False if another request already consumed it (a challenge yields at most one session)."""
        with self._lock:
            return self._items.pop(challenge_id, None) is not None


def login_seconds(allowed: Any) -> int:
    """How long a login lasts: what the player allowed in the wallet, never more than one day. An unusable value counts as one day."""
    if isinstance(allowed, bool) or not isinstance(allowed, (int, float)) or allowed != allowed:
        return SESSION_MAX_SECONDS
    return int(max(SESSION_MIN_SECONDS, min(allowed, SESSION_MAX_SECONDS)))


def remembered(wallet: Any) -> bool:
    """May the browser keep this login in a cookie? Only HiveAuth, whose player sets a time in the app. A page cannot see whether Keychain is locked, so a
    Keychain login lives in the open page only."""
    return wallet == "hiveauth"


# sessions

@dataclass
class Session:
    account: str
    issued: float
    last_used: float
    wallet: str = ""

    @property
    def expires(self) -> float:
        """The moment this login ends, used or not."""
        return self.issued + SESSION_MAX_SECONDS

    def over(self, now: float) -> bool:
        return now > self.expires or (not remembered(self.wallet) and now - self.last_used > PAGE_IDLE_SECONDS)


class Sessions:
    """Opaque tokens, stored only as SHA-256 hashes (the token itself is 256 random bits, so a leaked file opens no session). `path=None` keeps them in
    memory (tests); a server passes `<root>/auth/sessions.sqlite3` (folder 0700, file 0600). No key, signature, IP or device name is stored.
    `login_history` remembers who logged in and out for 90 days (maintainer, 29 Dec 2026); `python3 -m ceres.login_history` reads it."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._moves: dict[str, tuple[str, float]] = {}   # hash of a handover code -> (hash of the token it moves, end). Memory only.
        self._left: dict[str, float] = {}                # logins whose page is gone and whose next page is not there yet -> when they end
        self._old: dict[str, tuple[str, float]] = {}     # a token that moved -> (the new one, end): the left page's last saves may arrive after the move
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(path.parent, 0o700)
            os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
            os.chmod(path, 0o600)
        self._db = sqlite3.connect(str(path) if path is not None else ":memory:", timeout=5, check_same_thread=False, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, account TEXT NOT NULL, issued REAL NOT NULL,"
                         " last_used REAL NOT NULL, wallet TEXT NOT NULL DEFAULT '')")
        self._db.execute("CREATE INDEX IF NOT EXISTS sessions_account ON sessions (account)")
        # Only a HiveAuth login may outlive the page it was made on. This also ends the Keychain logins 1.17.0 and 1.17.1 stored (incident, 29 Dec 2026).
        self._db.execute("DELETE FROM sessions WHERE wallet <> 'hiveauth'")
        if path is not None:
            self.note("start")

    def note(self, event: str, account: str = "", wallet: str = "", now: float | None = None) -> None:
        """Remember one login or logout. It only informs: a full or locked file never stops the login itself."""
        now = time.time() if now is None else now
        with self._lock:
            try:
                self._db.execute("CREATE TABLE IF NOT EXISTS login_history (at REAL NOT NULL, account TEXT NOT NULL, event TEXT NOT NULL,"
                                 " wallet TEXT NOT NULL DEFAULT '')")   # here, so it also starts later when the disk was full at the start
                self._db.execute("DELETE FROM login_history WHERE at < ?", (now - HISTORY_SECONDS,))
                self._db.execute("INSERT INTO login_history VALUES (?, ?, ?, ?)", (now, account, event, wallet if wallet in WALLETS else ""))
            except sqlite3.Error as exc:
                logger.warning("the login history was not written: %s", type(exc).__name__)

    def forget(self, account: str) -> None:
        """The player deletes all saved data: every login and the login history of the account go, or neither."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute("DELETE FROM sessions WHERE account = ?", (account,))
                if self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'login_history'").fetchone():
                    self._db.execute("DELETE FROM login_history WHERE account = ?", (account,))
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    @staticmethod
    def _hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, account: str, now: float | None = None, wallet: str = "", lasts: int = SESSION_MAX_SECONDS) -> str:
        """`lasts` (seconds, see `login_seconds`): a shorter login is stored with an earlier `issued`, so the file stays readable for an older version."""
        now = time.time() if now is None else now
        issued = now - (SESSION_MAX_SECONDS - lasts)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute("DELETE FROM sessions WHERE issued < ?", (now - SESSION_MAX_SECONDS,))
                self._db.execute("DELETE FROM sessions WHERE token_hash IN (SELECT token_hash FROM sessions WHERE account = ?"
                                 " ORDER BY last_used DESC, issued DESC LIMIT -1 OFFSET ?)", (account, MAX_SESSIONS_PER_ACCOUNT - 1))
                if self._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] >= MAX_SESSIONS:
                    raise AuthError("too many open sessions; try again shortly")
                self._db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", (self._hash(token), account, issued, now, wallet if wallet in WALLETS else ""))
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:   # a full disk rolls back by itself; a second ROLLBACK would hide that error
                    self._db.execute("ROLLBACK")
                raise
        return token

    def get(self, token: Any, now: float | None = None) -> Session | None:
        """The live session of a token (this counts as a use), or None."""
        if not isinstance(token, str) or not 20 <= len(token) <= 100:
            return None
        now = time.time() if now is None else now
        key = self._hash(token)
        with self._lock:
            key = self._now(key, now)
            if self._left.get(key, now) < now:
                return None
            row = self._db.execute("SELECT account, issued, last_used, wallet FROM sessions WHERE token_hash = ?", (key,)).fetchone()
            if row is None:
                return None
            item = Session(*row)
            if item.over(now):
                try:
                    self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (key,))
                except sqlite3.OperationalError:   # full or locked: it is over either way
                    pass
                return None
            if now - item.last_used >= SESSION_TOUCH_SECONDS:
                try:
                    self._db.execute("UPDATE sessions SET last_used = ? WHERE token_hash = ?", (now, key))
                    item.last_used = now
                except sqlite3.OperationalError:   # full or locked: the login is still valid; the next request writes it
                    pass
            return item

    def account_for(self, token: Any, now: float | None = None) -> str | None:
        item = self.get(token, now)
        return item.account if item else None

    # The player goes from the board to Cards or back. A Keychain login is never stored, so the page
    # that is left asks for a code (`offer`), and the next page of the same tab trades it once for a NEW token (`take`). The left page may have sent its last
    # edits while it closed, so the old token still stands for this login until the code would have run out (HANDOVER_SECONDS after the click), then never
    # again. It stays the same login: its start and its end do not change, and a log out ends both. A login nobody picks up ends (`end_left`).
    def _now(self, key: str, now: float) -> str:
        """The stored token behind this one: itself, or for a moment the one it moved to. Call with the lock held."""
        seen = set()
        while key in self._old and key not in seen and self._old[key][1] >= now:
            seen.add(key)
            key = self._old[key][0]
        return key

    def offer(self, token: Any, now: float | None = None) -> str | None:
        """A code for the next page, good once and for HANDOVER_SECONDS. Only for a Keychain login; a newer code replaces the one before."""
        now = time.time() if now is None else now
        item = self.get(token, now)
        if item is None or item.wallet != "keychain":
            return None
        key, code = self._hash(token), secrets.token_urlsafe(32)
        with self._lock:
            if key in self._old or key in self._left:   # its page is gone
                return None
            self._moves = {old: move for old, move in self._moves.items() if move[0] != key and move[1] >= now}
            self._moves[self._hash(code)] = (key, now + HANDOVER_SECONDS)
        return code

    def leave(self, token: Any, now: float | None = None) -> str:
        """The page is gone. "waits": for the next page, from now until the code runs out; "known": that was said before, or it moved on; "": no code."""
        now = time.time() if now is None else now
        if not isinstance(token, str):
            return ""
        key = self._hash(token)
        with self._lock:
            if key in self._old or key in self._left:
                return "known"
            ends = max((end for held, end in self._moves.values() if held == key and end >= now), default=None)
            if ends is not None:
                self._left[key] = ends
            return "" if ends is None else "waits"

    def take(self, code: Any, account: Any, now: float | None = None) -> tuple[str, Session] | None:
        """The next page's own token for the login behind this code. Any attempt uses the code up."""
        now = time.time() if now is None else now
        if not isinstance(code, str) or not 20 <= len(code) <= 100:
            return None
        with self._lock:
            key, ends = self._moves.pop(self._hash(code), ("", 0.0))
            if ends < now:
                return None
            row = self._db.execute("SELECT account, issued, last_used, wallet FROM sessions WHERE token_hash = ?", (key,)).fetchone()
            item = Session(*row) if row else None
            if item is None or item.account != account or item.over(now):
                return None
            token = secrets.token_urlsafe(32)
            self._db.execute("UPDATE sessions SET token_hash = ? WHERE token_hash = ?", (self._hash(token), key))
            self._left.pop(key, None)
            self._old = {old: move for old, move in self._old.items() if move[1] >= now}
            self._old[key] = (self._hash(token), ends)
            return token, item

    def end_left(self, now: float | None = None) -> None:
        """End the logins whose page is gone and which no next page picked up in time."""
        now = time.time() if now is None else now
        ended = []
        with self._lock:
            for key in [key for key, end in self._left.items() if end < now]:
                row = self._db.execute("SELECT account, wallet FROM sessions WHERE token_hash = ?", (key,)).fetchone()
                self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (key,))
                del self._left[key]   # last: after an error the token still opens nothing
                ended += [row] if row else []
        for account, wallet in ended:
            self.note("logout", account, wallet, now)

    def revoke(self, token: Any) -> None:
        if isinstance(token, str):
            with self._lock:
                self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (self._now(self._hash(token), time.time()),))

    def revoke_account(self, account: str) -> int:
        with self._lock:
            return self._db.execute("DELETE FROM sessions WHERE account = ?", (account,)).rowcount
