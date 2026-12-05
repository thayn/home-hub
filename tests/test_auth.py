import pytest
from home_hub.auth import (
    LOCKOUT_SECONDS,
    MAX_FAILURES,
    SESSION_TTL,
    AuthError,
    ParentLock,
    validate_pattern,
)
from home_hub.chores import connect

Z = [0, 1, 2, 4, 6, 7, 8]  # a "Z"


@pytest.fixture
def lock():
    t = {"now": 1000.0}
    lk = ParentLock(connect(":memory:"), ("dad", "mom"), clock=lambda: t["now"])
    lk.t = t
    lk.set_pattern("dad", Z)
    return lk


def test_pattern_rules():
    with pytest.raises(AuthError, match="at least"):
        validate_pattern([0, 1, 2])
    with pytest.raises(AuthError, match="once"):
        validate_pattern([0, 1, 0, 3])
    with pytest.raises(AuthError, match="jumps over"):
        validate_pattern([0, 2, 5, 8])  # 0 -> 2 skips 1
    validate_pattern([1, 0, 2, 5])  # 0 -> 2 is fine once 1 is used
    validate_pattern([0, 5, 6, 1])  # knight-style moves don't cross a dot


def test_only_hash_stored(lock):
    salt, digest = lock.db.execute("SELECT salt, hash FROM parent_patterns WHERE person='dad'").fetchone()
    assert b"0-1-2" not in digest and len(digest) == 64 and len(salt) == 16


def test_unlock_and_sliding_timeout(lock):
    token, ttl = lock.unlock("dad", Z)
    assert ttl == SESSION_TTL == 180
    lock.t["now"] += 170
    assert lock.session(token) == "dad"  # use slides the window
    lock.t["now"] += 170
    assert lock.session(token) == "dad"
    lock.t["now"] += SESSION_TTL
    assert lock.session(token) is None  # 3 idle minutes: pattern needed again


def test_wrong_pattern_and_lockout(lock):
    for _ in range(MAX_FAILURES - 1):
        with pytest.raises(AuthError, match="didn't match"):
            lock.unlock("dad", [0, 3, 6, 7])
    with pytest.raises(AuthError, match="Too many"):
        lock.unlock("dad", [0, 3, 6, 7])
    with pytest.raises(AuthError, match="Too many"):
        lock.unlock("dad", Z)  # even the right one, during lockout
    lock.t["now"] += LOCKOUT_SECONDS + 1
    lock.unlock("dad", Z)


def test_kids_and_unset_parents_cannot_unlock(lock):
    with pytest.raises(AuthError, match="Only parents"):
        lock.unlock("alex", Z)
    with pytest.raises(AuthError, match="No pattern"):
        lock.unlock("mom", Z)
    with pytest.raises(AuthError, match="Only parents"):
        lock.set_pattern("alex", Z)


def test_lock_and_pattern_change_end_sessions(lock):
    t1, _ = lock.unlock("dad", Z)
    lock.lock(t1)
    assert lock.session(t1) is None
    t2, _ = lock.unlock("dad", Z)
    lock.set_pattern("dad", [2, 4, 6, 7])
    assert lock.session(t2) is None
    with pytest.raises(AuthError):
        lock.unlock("dad", Z)
    lock.unlock("dad", [2, 4, 6, 7])
