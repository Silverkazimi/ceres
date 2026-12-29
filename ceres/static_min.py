"""Speed review #7 (2026-12-21): serve Ceres's own JS and CSS without comments, pre-compressed, with no build step.

About a third of the shipped JavaScript and over half of the CSS is comments (history and rulings, kept in the
source on purpose). The browser never needs them. This module removes them at serve time, memoised per file by
(mtime, size), and keeps one gzip copy of the result.

Safety rules:
* Line structure is kept: a removed comment leaves its newlines behind, so a stack trace's line numbers still
  match the source file.
* Strings, template literals (with nested `${...}`) and regular-expression literals are copied untouched.
* `/*! ... */` comments are kept (licence notices).
* Anything the scanner is not sure of (an unterminated string, template, regex or comment) returns None and the
  caller serves the file exactly as it is on disk.
* `vendor/` is never touched (callers pass only Ceres's own files).
"""

from __future__ import annotations

import gzip
import hashlib
import threading
from pathlib import Path

_KEYWORDS_BEFORE_REGEX = frozenset({
    "return", "typeof", "case", "do", "else", "in", "instanceof", "new", "delete", "void", "throw", "yield",
    "await", "of",
})
_IDENT = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")


def _comment_newlines(text: str) -> str:
    return "\n" * text.count("\n")


def strip_css(source: str) -> str | None:
    out: list[str] = []
    i, n = 0, len(source)
    start = 0
    while i < n:
        ch = source[i]
        if ch in "\"'":
            end = i + 1
            while end < n and source[end] != ch:
                if source[end] == "\\":
                    end += 1
                elif source[end] == "\n":
                    return None
                end += 1
            if end >= n:
                return None
            i = end + 1
        elif ch == "/" and source.startswith("/*", i):
            end = source.find("*/", i + 2)
            if end < 0:
                return None
            if source.startswith("/*!", i):
                i = end + 2
                continue
            out.append(source[start:i])
            out.append(_comment_newlines(source[i:end + 2]))
            i = start = end + 2
        else:
            i += 1
    out.append(source[start:])
    return "".join(out)


def strip_js(source: str) -> str | None:
    """Remove `//` and `/* */` comments from an ES module. None when unsure."""
    out: list[str] = []
    n = len(source)
    i = 0
    start = 0
    prev = ""  # the last significant token's kind: "" (start), "ident", "num", "punct:<c>", "regex", "string"
    prev_word = ""
    # Stack of contexts: "code" entries carry their open-brace depth; "tmpl" marks an open template literal.
    braces: list[int] = [0]

    def regex_allowed() -> bool:
        if prev in ("", "regex") or prev.startswith("punct:"):
            return prev not in ("punct:)", "punct:]", "punct:}")
        if prev == "ident":
            return prev_word in _KEYWORDS_BEFORE_REGEX
        return False

    def scan_template(pos: int) -> int | None:
        """pos is just after a backtick or a closing `}` of `${...}`; returns the index after the closing backtick,
        or the index after `${` (negative-encoded) when an expression starts."""
        while pos < n:
            c = source[pos]
            if c == "\\":
                pos += 2
                continue
            if c == "`":
                return pos + 1
            if c == "$" and pos + 1 < n and source[pos + 1] == "{":
                return -(pos + 2)
            pos += 1
        return None

    while i < n:
        ch = source[i]
        if ch in " \t\r\n\f\v\u00a0\ufeff\u2028\u2029":
            i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            end = source.find("\n", i)
            end = n if end < 0 else end
            out.append(source[start:i])
            i = start = end
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*/", i + 2)
            if end < 0:
                return None
            if source.startswith("/*!", i):
                i = end + 2
                continue
            out.append(source[start:i])
            block = source[i:end + 2]
            # A block comment that spans lines acts as a line break (ASI); keep its newlines, or one space.
            out.append(_comment_newlines(block) or " ")
            i = start = end + 2
            continue
        if ch in "\"'":
            end = i + 1
            while end < n and source[end] != ch:
                if source[end] == "\\":
                    end += 1
                elif source[end] == "\n":
                    return None
                end += 1
            if end >= n:
                return None
            i = end + 1
            prev = "string"
            continue
        if ch == "`":
            res = scan_template(i + 1)
            if res is None:
                return None
            if res < 0:
                braces.append(0)
                i = -res
                prev = "punct:{"
            else:
                i = res
                prev = "string"
            continue
        if ch == "/":
            if regex_allowed():
                end = i + 1
                in_class = False
                while end < n:
                    c = source[end]
                    if c == "\\":
                        end += 2
                        continue
                    if c == "\n":
                        return None
                    if in_class:
                        if c == "]":
                            in_class = False
                    elif c == "[":
                        in_class = True
                    elif c == "/":
                        break
                    end += 1
                if end >= n:
                    return None
                end += 1
                while end < n and source[end] in _IDENT:
                    end += 1
                i = end
                prev = "regex"
                continue
            i += 1
            prev = "punct:/"
            continue
        if ch == "{":
            braces[-1] += 1
            i += 1
            prev = "punct:{"
            continue
        if ch == "}":
            if braces[-1] == 0:
                if len(braces) == 1:
                    return None
                braces.pop()  # end of a template `${...}`: back inside the template text
                res = scan_template(i + 1)
                if res is None:
                    return None
                if res < 0:
                    braces.append(0)
                    i = -res
                    prev = "punct:{"
                else:
                    i = res
                    prev = "string"
                continue
            braces[-1] -= 1
            i += 1
            prev = "punct:}"
            continue
        if ch in _IDENT or ord(ch) > 127:
            end = i + 1
            while end < n and (source[end] in _IDENT or ord(source[end]) > 127):
                end += 1
            word = source[i:end]
            if ch.isdigit():
                prev = "num"
                # 1.5e-3 / .5 / 0x1F style literals: consume a following fraction or exponent.
                while end < n and (source[end] in _IDENT or source[end] == "." or
                                   (source[end] in "+-" and source[end - 1] in "eE" and not source[i:end].lower().startswith("0x"))):
                    end += 1
            else:
                prev = "ident"
                prev_word = word
            i = end
            continue
        if ch == "." and i + 1 < n and source[i + 1].isdigit():
            end = i + 1
            while end < n and (source[end] in _IDENT or source[end] == "." or (source[end] in "+-" and source[end - 1] in "eE")):
                end += 1
            i = end
            prev = "num"
            continue
        if ch == "#" and i == 0 and source.startswith("#!"):
            end = source.find("\n")
            i = n if end < 0 else end
            continue
        prev = "punct:" + ch
        i += 1
    if len(braces) != 1:
        return None
    out.append(source[start:])
    return "".join(out)


class _Entry:
    __slots__ = ("key", "body", "gzip_body", "etag")

    def __init__(self, key, body: bytes):
        self.key = key
        self.body = body
        self.gzip_body = gzip.compress(body, compresslevel=9, mtime=0)
        self.etag = '"m' + hashlib.sha256(body).hexdigest()[:30] + '"'


_cache: dict[str, _Entry] = {}
_cache_lock = threading.Lock()


def served_bytes(path: Path) -> _Entry | None:
    """The comment-free, pre-compressed copy of one of Ceres's own .js/.css files, or None to serve it as is."""
    suffix = path.suffix.lower()
    if suffix not in (".js", ".css"):
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (stat.st_mtime_ns, stat.st_size)
    name = str(path)
    with _cache_lock:
        entry = _cache.get(name)
        if entry is not None and entry.key == key:
            return entry
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    stripped = strip_js(source) if suffix == ".js" else strip_css(source)
    body = (source if stripped is None else stripped).encode("utf-8")
    entry = _Entry(key, body)
    with _cache_lock:
        _cache[name] = entry
    return entry


_raw_hash_cache: dict[str, tuple[tuple[int, int], str]] = {}


def content_hash(path: Path) -> str | None:
    """Speed review #3 (review F2): 12 hex digits of the bytes `/static` serves for this file -- the comment-free copy
    for .js/.css, the file itself otherwise -- memoised by (mtime, size). The page puts it in every versioned URL as
    `&h=`, and a response is cached `immutable` only when it matches the bytes being sent."""
    entry = served_bytes(path)
    if entry is not None:
        return entry.etag[2:14]
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (stat.st_mtime_ns, stat.st_size)
    name = str(path)
    with _cache_lock:
        cached = _raw_hash_cache.get(name)
        if cached is not None and cached[0] == key:
            return cached[1]
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return None
    with _cache_lock:
        _raw_hash_cache[name] = (key, digest)
    return digest
