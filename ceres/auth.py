""": the optional Posting-key login (off-chain proof of account ownership).

A player who wants their routing setup and staged changes kept in a server space proves they own the account by signing ONE harmless text with a Posting
key (Hive Keychain `requestSignBuffer` / HiveAuth challenge). It is not a transaction: nothing is broadcast and nothing is paid. The server checks the
signature against the account's CURRENT Posting authority read from a Hive node (one by-account read), then issues a session token.

Pure functions, the pending challenges (memory only) and the sessions (one small SQLite file, so a restart or a deploy ends no login). No network here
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
DAY = 24 * 3600
# Owner, 30 Dec 2026: "no login can end, unless the wallet forces an end". HiveAuth: as long as the player allowed in the Keychain app (1 hour, 1 day, 1 week
# or 1 month there), never longer. Keychain tells no page when it is locked: 2 days. Fixed from the login; no visit extends it.
KEYCHAIN_SECONDS = 2 * DAY
SESSION_DEFAULT_SECONDS = DAY   # the wallet named no time
SESSION_MAX_SECONDS = 30 * DAY   # the app's longest choice
SESSION_MIN_SECONDS = 60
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


def login_seconds(allowed: Any, wallet: str = "") -> int:
    """How long a login lasts: with Keychain 2 days, with HiveAuth what the player allowed in the app. A missing or unusable time counts as one day."""
    if wallet == "keychain":
        return KEYCHAIN_SECONDS
    if isinstance(allowed, bool) or not isinstance(allowed, (int, float)) or allowed != allowed:
        return SESSION_DEFAULT_SECONDS
    return int(max(SESSION_MIN_SECONDS, min(allowed, SESSION_MAX_SECONDS)))


# sessions

@dataclass
class Session:
    account: str
    issued: float
    last_used: float
    wallet: str = ""
    ends: float | None = None   # None: made by 1.17.4 or older, which ends every login 1 day after `issued`

    @property
    def expires(self) -> float:
        """The moment this login ends, used or not."""
        return self.issued + DAY if self.ends is None else self.ends


class Sessions:
    """Opaque tokens, stored only as SHA-256 hashes (the token itself is 256 random bits, so a leaked file opens no session). `path=None` keeps them in
    memory (tests); a server passes `<root>/auth/sessions.sqlite3` (folder 0700, file 0600). No key, signature, IP or device name is stored.
    `login_history` remembers who logged in and out for 90 days (maintainer, 29 Dec 2026); `python3 -m ceres.login_history` reads it."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(path.parent, 0o700)
            os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
            os.chmod(path, 0o600)
        self._db = sqlite3.connect(str(path) if path is not None else ":memory:", timeout=5, check_same_thread=False, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, account TEXT NOT NULL, issued REAL NOT NULL,"
                         " last_used REAL NOT NULL, wallet TEXT NOT NULL DEFAULT '')")
        self._db.execute("CREATE INDEX IF NOT EXISTS sessions_account ON sessions (account)")
        # A table of its own: an older version writes exactly five values into `sessions`, so a column there would break going back to it.
        self._db.execute("CREATE TABLE IF NOT EXISTS session_ends (token_hash TEXT PRIMARY KEY, ends REAL NOT NULL)")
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

    def create(self, account: str, now: float | None = None, wallet: str = "", lasts: int = SESSION_DEFAULT_SECONDS) -> str:
        """`lasts` (seconds, see `login_seconds`): a login under 1 day is stored with an earlier `issued`, so an older version does not keep it longer."""
        now = time.time() if now is None else now
        issued = now - max(0, DAY - lasts)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute("DELETE FROM sessions WHERE COALESCE((SELECT ends FROM session_ends e WHERE e.token_hash = sessions.token_hash), issued + ?) < ?", (DAY, now))
                self._db.execute("DELETE FROM session_ends WHERE token_hash NOT IN (SELECT token_hash FROM sessions)")
                self._db.execute("DELETE FROM sessions WHERE token_hash IN (SELECT token_hash FROM sessions WHERE account = ?"
                                 " ORDER BY last_used DESC, issued DESC LIMIT -1 OFFSET ?)", (account, MAX_SESSIONS_PER_ACCOUNT - 1))
                if self._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] >= MAX_SESSIONS:
                    raise AuthError("too many open sessions; try again shortly")
                self._db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", (self._hash(token), account, issued, now, wallet if wallet in WALLETS else ""))
                self._db.execute("INSERT INTO session_ends VALUES (?, ?)", (self._hash(token), now + lasts))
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
            row = self._db.execute("SELECT account, issued, last_used, wallet, ends FROM sessions LEFT JOIN session_ends USING (token_hash) WHERE token_hash = ?",
                                   (key,)).fetchone()
            if row is None:
                return None
            item = Session(*row)
            if now > item.expires:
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

    def revoke(self, token: Any) -> None:
        if isinstance(token, str):
            with self._lock:
                self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (self._hash(token),))

    def revoke_account(self, account: str) -> int:
        with self._lock:
            return self._db.execute("DELETE FROM sessions WHERE account = ?", (account,)).rowcount
