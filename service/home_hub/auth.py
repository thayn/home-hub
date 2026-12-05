"""Parent pattern lock and short sessions.

A parent unlocks with a 9-dot pattern (like a phone's lock screen). That opens a
session that stays open while they keep using it and closes after
``SESSION_TTL`` seconds of inactivity, so they don't redraw the pattern for every
approval. Viewing (calendars, lists, chore status) never needs it; adding,
changing and signing off chores and rewards does.

Dots are numbered 0-8 left-to-right, top-to-bottom::

    0 1 2
    3 4 5
    6 7 8

Patterns are stored only as salted scrypt hashes. Repeated wrong patterns lock
that parent out for a while. A 3x3 pattern is a household speed bump, not bank
security: it keeps kids out of the approve button.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

SESSION_TTL = 180  # seconds of inactivity before the pattern is needed again
MIN_DOTS = 4
MAX_FAILURES = 5  # wrong patterns in a row before a lockout
LOCKOUT_SECONDS = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS parent_patterns (
    person TEXT PRIMARY KEY,
    salt   BLOB NOT NULL,
    hash   BLOB NOT NULL
);
"""

# Moving between two dots that have a third exactly between them passes over it.
_MIDPOINT = {
    frozenset(p): m
    for p, m in [((0, 2), 1), ((3, 5), 4), ((6, 8), 7), ((0, 6), 3), ((1, 7), 4),
                 ((2, 8), 5), ((0, 8), 4), ((2, 6), 4)]
}


class AuthError(Exception):
    pass


def validate_pattern(dots: list[int]) -> tuple[int, ...]:
    if len(dots) < MIN_DOTS:
        raise AuthError(f"Use at least {MIN_DOTS} dots.")
    if any(not isinstance(d, int) or d < 0 or d > 8 for d in dots):
        raise AuthError("Dots are numbered 0 to 8.")
    if len(set(dots)) != len(dots):
        raise AuthError("Each dot can be used once.")
    seen: set[int] = set()
    for a, b in pairwise(dots):
        seen.add(a)
        mid = _MIDPOINT.get(frozenset((a, b)))
        if mid is not None and mid not in seen:
            raise AuthError("That line jumps over a dot it hasn't used yet.")
    return tuple(dots)


def _hash(dots: tuple[int, ...], salt: bytes) -> bytes:
    return hashlib.scrypt("-".join(map(str, dots)).encode(), salt=salt, n=2**14, r=8, p=1)


@dataclass
class Session:
    person: str
    expires: float


class ParentLock:
    def __init__(self, conn: sqlite3.Connection, parents: tuple[str, ...],
                 clock: Callable[[], float] = time.monotonic):
        self.db = conn
        self.parents = parents
        self.clock = clock
        self.db.executescript(SCHEMA)
        self._sessions: dict[str, Session] = {}
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    # -------------------------------------------------------------- patterns

    def has_pattern(self, person: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM parent_patterns WHERE person = ?", (person,)
        ).fetchone() is not None

    def set_pattern(self, person: str, dots: list[int]) -> None:
        """Set or replace a parent's pattern. Callers decide who may do this."""
        if person not in self.parents:
            raise AuthError("Only parents have a pattern.")
        pattern = validate_pattern(dots)
        salt = secrets.token_bytes(16)
        self.db.execute(
            "INSERT INTO parent_patterns (person, salt, hash) VALUES (?, ?, ?)"
            " ON CONFLICT(person) DO UPDATE SET salt = excluded.salt, hash = excluded.hash",
            (person, salt, _hash(pattern, salt)),
        )
        self.end_sessions_for(person)

    def _check(self, person: str, dots: list[int]) -> bool:
        row = self.db.execute(
            "SELECT salt, hash FROM parent_patterns WHERE person = ?", (person,)
        ).fetchone()
        if row is None:
            return False
        try:
            pattern = validate_pattern(dots)
        except AuthError:
            return False
        return hmac.compare_digest(_hash(pattern, row[0]), row[1])

    # -------------------------------------------------------------- sessions

    def unlock(self, person: str, dots: list[int]) -> tuple[str, int]:
        """Return (token, seconds until it times out) or raise AuthError."""
        if person not in self.parents:
            raise AuthError("Only parents can unlock this.")
        now = self.clock()
        until = self._locked_until.get(person, 0)
        if now < until:
            raise AuthError(f"Too many tries. Wait {int(until - now) + 1} seconds.")
        if not self.has_pattern(person):
            raise AuthError("No pattern is set up yet for this parent.")
        if not self._check(person, dots):
            n = self._failures.get(person, 0) + 1
            self._failures[person] = n
            if n >= MAX_FAILURES:
                self._failures[person] = 0
                self._locked_until[person] = now + LOCKOUT_SECONDS
                raise AuthError(f"Too many tries. Wait {LOCKOUT_SECONDS} seconds.")
            raise AuthError("That pattern didn't match.")
        self._failures.pop(person, None)
        token = secrets.token_urlsafe(24)
        self._sessions[token] = Session(person, now + SESSION_TTL)
        return token, SESSION_TTL

    def session(self, token: str | None) -> str | None:
        """The parent behind a live token, sliding its timeout; None if expired/unknown."""
        if not token:
            return None
        s = self._sessions.get(token)
        now = self.clock()
        if s is None or now >= s.expires:
            self._sessions.pop(token, None)
            return None
        s.expires = now + SESSION_TTL
        return s.person

    def lock(self, token: str) -> None:
        self._sessions.pop(token, None)

    def end_sessions_for(self, person: str) -> None:
        for t in [t for t, s in self._sessions.items() if s.person == person]:
            del self._sessions[t]
