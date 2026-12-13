"""Chore engine: deterministic, no LLM, no Home Assistant.

Everything here is plain code over SQLite so the chore system works with the
agents switched off. Agents (later) call these same functions.

Model (see design notes, "Chores — model"):

- A **chore** is either *scheduled* — recurring on weekdays or one-time on a
  date — or a **pool** chore (an "extra"), which is never scheduled. A scheduled
  chore is either **assigned** ("fixed": every kid picked gets their own copy,
  e.g. "Make bed" for all three) or **shared** (one copy a day, handed to one of
  the kids picked by the balancer).
- Scheduled chores get daily **assignments**, created lazily and idempotently by
  ``plan_day``. Shared chores **rotate**: each time one is due it goes to the
  next kid in household order after whoever had it last, skipping anyone away.
  A chore's first turn goes to the kid with the fewest shared chores that day, so
  several chores among the same kids start (and stay) spread out.
- **Pool chores form a library.** A parent *posts* one; it stays open until it's
  completed — no daily expiry. A kid who claims it but doesn't finish by the end
  of the day loses the claim and it goes back to unclaimed. Once approved it
  returns to the library, out of the claimable list until a parent posts it
  again (we'll want to wash the car again some day).
- Completion flow: open -> done (kid) -> approved (parent, pays the ledger) or
  rejected (back to open). Scheduled chores left open when their day ends are
  ``expired``.
- The **pool** unlocks for a kid only after all of that day's non-pool chores
  assigned to them are checked off (done is enough; approval is not needed).
- Pay: points (assigned or pool chores) or money (pool chores only), stored as
  integers — money in cents.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

# Tunable rules (open decisions in the design notes; defaults chosen 2026-12-04).
MAX_OPEN_POOL_CLAIMS = 1  # a kid finishes a claimed extra before claiming another
POST_POOL_ON_CREATE = True  # a newly added pool chore is posted (claimable) straight away
REJECT_REOPENS = True  # a rejected chore goes back to open for a redo
# How a kid's list is ordered: one-time jobs first (they're the unusual ones), then
# rotating (shared) chores, then the everyday chores everyone has, then claimed extras.
CHORE_ORDER = ("CASE WHEN c.assignment = 'pool' THEN 3 WHEN c.frequency = 'one_time' THEN 0"
               " WHEN c.assignment = 'shared' THEN 1 ELSE 2 END")
EXTRAS_NEED_APPROVAL = True
PLAN_AHEAD_DAYS = 7     # days planned ahead (today included), so the week chart is real
PLAN_MAX_DAYS = 14      # how far ahead a parent can look (and plan) in the week chart  # extras unlock once today's chores are approved, not just checked off

SCHEMA = """
CREATE TABLE IF NOT EXISTS chores (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    frequency   TEXT NOT NULL CHECK (frequency IN ('recurring', 'one_time', 'on_demand')),
    assignment  TEXT NOT NULL CHECK (assignment IN ('fixed', 'shared', 'pool')),
    pay_type    TEXT NOT NULL CHECK (pay_type IN ('points', 'money')),
    amount      INTEGER NOT NULL CHECK (amount > 0),   -- points, or cents
    weekdays    TEXT NOT NULL DEFAULT '',              -- recurring: '0123456' (Mon=0)
    due_date    TEXT,                                  -- one_time: YYYY-MM-DD
    person      TEXT,                                  -- legacy single-kid fixed chores
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chore_members (
    chore_id INTEGER NOT NULL REFERENCES chores(id),
    person   TEXT NOT NULL,
    PRIMARY KEY (chore_id, person)
);
CREATE TABLE IF NOT EXISTS assignments (
    id          INTEGER PRIMARY KEY,
    chore_id    INTEGER NOT NULL REFERENCES chores(id),
    day         TEXT NOT NULL,         -- scheduled: the day; pool: the day it was posted
    person      TEXT,                  -- NULL = unclaimed pool chore
    status      TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'done', 'approved', 'rejected', 'expired')),
    claimed_at  TEXT,
    done_at     TEXT,
    decided_by  TEXT,
    decided_at  TEXT
);
CREATE INDEX IF NOT EXISTS assignments_day ON assignments (day, person);
-- Shared-chore rotation: who had each chore last. Kept apart from assignment
-- history so the rotation can start fresh (e.g. after switching from shuffling).
CREATE TABLE IF NOT EXISTS rotation (
    chore_id INTEGER PRIMARY KEY REFERENCES chores(id),
    last     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS planned_days (day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS away (person TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY (person, day));
CREATE TABLE IF NOT EXISTS ledger (
    id        INTEGER PRIMARY KEY,
    person    TEXT NOT NULL,
    currency  TEXT NOT NULL CHECK (currency IN ('points', 'money')),
    amount    INTEGER NOT NULL,        -- signed; money in cents
    source    TEXT NOT NULL,           -- 'chore' | 'reward'
    ref       INTEGER,
    at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rewards (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    cost         INTEGER NOT NULL CHECK (cost > 0),
    available_to TEXT NOT NULL,        -- comma-separated person ids
    active       INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS goals (
    person    TEXT PRIMARY KEY,
    reward_id INTEGER NOT NULL REFERENCES rewards(id)
);
CREATE TABLE IF NOT EXISTS redemptions (
    id          INTEGER PRIMARY KEY,
    reward_id   INTEGER NOT NULL REFERENCES rewards(id),
    person      TEXT NOT NULL,
    cost        INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    at          TEXT NOT NULL,
    decided_by  TEXT,
    decided_at  TEXT
);
"""


class ChoreError(Exception):
    """A rule was broken; the message is safe to show to the family."""


@dataclass(frozen=True)
class Roster:
    """What the engine needs to know about people (from household.toml)."""

    kids: tuple[str, ...]
    parents: tuple[str, ...]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn


class ChoreEngine:
    def __init__(self, conn: sqlite3.Connection, roster: Roster,
                 today: Callable[[], date] | None = None,
                 now: Callable[[], datetime] | None = None):
        """`now` should return the household's local time (naive). All dates and
        timestamps come from it, so day boundaries and claim times agree even when
        the server's clock runs on UTC. Tests may pass just `today`."""
        self.db = conn
        self.roster = roster
        if now is None:
            now = (lambda: datetime.combine(today(), datetime.now().time())) if today else datetime.now
        self.now = now
        self.today = today or (lambda: self.now().date())

    def _stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    # ------------------------------------------------------------------ setup

    def add_chore(
        self,
        name: str,
        *,
        frequency: str,
        assignment: str,
        amount: int,
        pay_type: str = "points",
        weekdays: str = "",
        due_date: date | None = None,
        person: str | None = None,
        members: list[str] | None = None,
    ) -> int:
        name = name.strip()
        if not name:
            raise ChoreError("A chore needs a name.")
        if amount <= 0:
            raise ChoreError("Pay must be more than zero.")
        if pay_type == "money" and assignment != "pool":
            raise ChoreError("Money is only for extra (pool) chores.")
        if assignment == "pool":
            # Extras aren't scheduled: they're posted on demand from the library.
            frequency, weekdays, due_date = "on_demand", "", None
        elif frequency == "recurring":
            weekdays = "".join(sorted(set(weekdays)))
            if not weekdays or any(c not in "0123456" for c in weekdays):
                raise ChoreError("Pick at least one day for a repeating chore.")
            due_date = None
        elif frequency == "one_time":
            if due_date is None:
                raise ChoreError("A one-time chore needs a date.")
            weekdays = ""
        else:
            raise ChoreError(f"Unknown frequency {frequency!r}.")
        if assignment == "fixed":
            # Each kid picked gets their own copy. `person` still accepted for one kid.
            picked = list(members or []) + ([person] if person else [])
            members = [m for m in dict.fromkeys(picked) if m in self.roster.kids]
            if not members:
                raise ChoreError("Pick at least one kid for this chore.")
            person = None
        elif assignment == "shared":
            members = [m for m in dict.fromkeys(members or []) if m in self.roster.kids]
            if len(members) < 2:
                raise ChoreError("A shared chore needs at least two kids.")
            if frequency == "one_time":
                raise ChoreError("Share repeating chores; give a one-time chore to one kid or the pool.")
            person = None
        elif assignment == "pool":
            person, members = None, []
        else:
            raise ChoreError(f"Unknown assignment {assignment!r}.")

        cur = self.db.execute(
            "INSERT INTO chores (name, frequency, assignment, pay_type, amount, weekdays,"
            " due_date, person, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (name, frequency, assignment, pay_type, amount, weekdays,
             due_date.isoformat() if due_date else None, person, self._stamp()),
        )
        chore_id = cur.lastrowid
        self.db.executemany(
            "INSERT INTO chore_members (chore_id, person) VALUES (?, ?)",
            [(chore_id, m) for m in members],
        )
        if assignment == "pool":
            if POST_POOL_ON_CREATE:
                self._post(chore_id)
            return chore_id
        # Days already planned get the new chore too (e.g. added mid-morning), in order
        # so a shared chore's rotation runs forward through the week.
        for row in self.db.execute("SELECT day FROM planned_days ORDER BY day").fetchall():
            d = date.fromisoformat(row["day"])
            if d >= self.today():
                self._plan_chore(self._chore(chore_id), d)
        return chore_id

    # ------------------------------------------------------------ pool library

    def _live_posting(self, chore_id: int) -> sqlite3.Row | None:
        """The pool chore's current posting, if it's out (unclaimed, claimed or awaiting OK)."""
        return self.db.execute(
            "SELECT * FROM assignments WHERE chore_id = ? AND status IN ('open', 'rejected', 'done')",
            (chore_id,),
        ).fetchone()

    def _post(self, chore_id: int) -> int:
        return self.db.execute(
            "INSERT INTO assignments (chore_id, day, person) VALUES (?, ?, NULL)",
            (chore_id, self.today().isoformat()),
        ).lastrowid

    def post_pool_chore(self, chore_id: int) -> int:
        """Put a library extra back up for grabs."""
        chore = self._chore(chore_id)
        if chore is None or not chore["active"] or chore["assignment"] != "pool":
            raise ChoreError("That isn't an extra chore.")
        if self._live_posting(chore_id):
            raise ChoreError("That extra is already up for grabs.")
        return self._post(chore_id)

    def unpost_pool_chore(self, chore_id: int) -> None:
        """Take an unclaimed extra back down."""
        cur = self.db.execute(
            "DELETE FROM assignments WHERE chore_id = ? AND person IS NULL AND status = 'open'",
            (chore_id,),
        )
        if cur.rowcount == 0:
            raise ChoreError("Only an unclaimed extra can be taken down.")

    def pool_library(self) -> list[dict]:
        """Every extra, with where it is now: library | posted | claimed | waiting."""
        out = []
        for c in self.db.execute(
            "SELECT * FROM chores WHERE active = 1 AND assignment = 'pool' ORDER BY name"
        ).fetchall():
            live = self._live_posting(c["id"])
            if live is None:
                state, who = "library", None
            elif live["status"] == "done":
                state, who = "waiting", live["person"]
            elif live["person"]:
                state, who = "claimed", live["person"]
            else:
                state, who = "posted", None
            last = self.db.execute(
                "SELECT MAX(decided_at) AS at FROM assignments WHERE chore_id = ? AND status = 'approved'",
                (c["id"],),
            ).fetchone()["at"]
            out.append({"id": c["id"], "name": c["name"], "pay_type": c["pay_type"],
                        "amount": c["amount"], "state": state, "person": who,
                        "last_done": last})
        return out

    def deactivate_chore(self, chore_id: int) -> None:
        self.db.execute("UPDATE chores SET active = 0 WHERE id = ?", (chore_id,))
        self._clear_removed()

    def _clear_removed(self) -> None:
        """Drop unfinished copies of removed chores: today's and later ones, and any
        posted or claimed extra. Copies a kid already checked off stay, so a parent
        can still approve them and nobody loses points for work done; past days
        are history and stay too."""
        self.db.execute(
            "DELETE FROM assignments WHERE status IN ('open', 'rejected')"
            " AND chore_id IN (SELECT id FROM chores WHERE active = 0)"
            " AND (day >= ? OR chore_id IN (SELECT id FROM chores WHERE assignment = 'pool'))",
            (self.today().isoformat(),),
        )

    def set_away(self, person: str, day: date, away: bool = True) -> None:
        """Mark a kid away (or back). Days already planned are updated: away drops their
        open everyday chores and passes their rotating ones to the next kid in line;
        back gives them their everyday chores again."""
        d = day.isoformat()
        planned = day >= self.today() and self.db.execute(
            "SELECT 1 FROM planned_days WHERE day = ?", (d,)).fetchone()
        if away:
            self.db.execute("INSERT OR IGNORE INTO away VALUES (?, ?)", (person, d))
            if not planned:
                return
            for a in self.db.execute(
                "SELECT a.id, a.chore_id, c.assignment FROM assignments a JOIN chores c"
                " ON c.id = a.chore_id WHERE a.person = ? AND a.day = ? AND a.status = 'open'"
                " AND c.assignment != 'pool'", (person, d)).fetchall():
                if a["assignment"] == "fixed":
                    self.db.execute("DELETE FROM assignments WHERE id = ?", (a["id"],))
                    continue
                members = self._members(self._chore(a["chore_id"]))
                i = members.index(person) if person in members else -1
                order = members[i + 1:] + members[:i + 1]
                nxt = next((m for m in order if m != person and not self._is_away(m, day)), None)
                if nxt is None:
                    self.db.execute("DELETE FROM assignments WHERE id = ?", (a["id"],))
                else:
                    self.db.execute("UPDATE assignments SET person = ? WHERE id = ?", (nxt, a["id"]))
        else:
            self.db.execute("DELETE FROM away WHERE person = ? AND day = ?", (person, d))
            if planned:
                for c in self.db.execute(
                    "SELECT * FROM chores WHERE active = 1 AND assignment = 'fixed'").fetchall():
                    self._plan_chore(c, day)  # idempotent per kid

    def chores(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM chores WHERE active = 1 ORDER BY id").fetchall()
        out = []
        for r in rows:
            c = dict(r)
            c["members"] = self._members(r)
            out.append(c)
        return out

    # --------------------------------------------------------------- planning

    def _chore(self, chore_id: int) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM chores WHERE id = ?", (chore_id,)).fetchone()

    def _members(self, chore: sqlite3.Row) -> list[str]:
        """Kids on a chore, in roster order. Legacy fixed chores stored one `person`."""
        rows = {m["person"] for m in self.db.execute(
            "SELECT person FROM chore_members WHERE chore_id = ?", (chore["id"],))}
        if not rows and chore["person"]:
            rows = {chore["person"]}
        return [k for k in self.roster.kids if k in rows]

    def _is_away(self, person: str, day: date) -> bool:
        return self.db.execute(
            "SELECT 1 FROM away WHERE person = ? AND day = ?", (person, day.isoformat())
        ).fetchone() is not None

    def _due(self, chore: sqlite3.Row, day: date) -> bool:
        if not chore["active"] or chore["frequency"] == "on_demand":
            return False
        if chore["frequency"] == "recurring":
            return str(day.weekday()) in chore["weekdays"]
        return chore["due_date"] == day.isoformat()

    def _pick_for_shared(self, chore: sqlite3.Row, day: date) -> str | None:
        """Next kid in the rotation; a chore's first turn goes where it spreads the load."""
        members = self._members(chore)
        present = [m for m in members if not self._is_away(m, day)]
        if not present:
            return None
        row = self.db.execute("SELECT last FROM rotation WHERE chore_id = ?", (chore["id"],)).fetchone()
        if row and row["last"] in members:
            i = members.index(row["last"])
            order = members[i + 1:] + members[: i + 1]
            return next(m for m in order if m in present)
        load = {m: self.db.execute(
            "SELECT COUNT(*) FROM assignments a JOIN chores c ON c.id = a.chore_id"
            " WHERE a.day = ? AND a.person = ? AND c.assignment = 'shared'",
            (day.isoformat(), m)).fetchone()[0] for m in present}
        return min(present, key=lambda m: load[m])  # ties: household order

    def _plan_chore(self, chore: sqlite3.Row, day: date) -> None:
        if not self._due(chore, day):
            return
        mode = chore["assignment"]
        if mode == "fixed":
            # One copy per kid; idempotent per (chore, day, kid).
            for kid in self._members(chore):
                if self._is_away(kid, day) or self.db.execute(
                    "SELECT 1 FROM assignments WHERE chore_id = ? AND day = ? AND person = ?",
                    (chore["id"], day.isoformat(), kid),
                ).fetchone():
                    continue
                self.db.execute(
                    "INSERT INTO assignments (chore_id, day, person) VALUES (?, ?, ?)",
                    (chore["id"], day.isoformat(), kid),
                )
            return
        if self.db.execute(
            "SELECT 1 FROM assignments WHERE chore_id = ? AND day = ?", (chore["id"], day.isoformat())
        ).fetchone():
            return
        if mode == "shared":
            person = self._pick_for_shared(chore, day)
            if person is None:
                return
            self.db.execute(
                "INSERT INTO rotation (chore_id, last) VALUES (?, ?)"
                " ON CONFLICT (chore_id) DO UPDATE SET last = excluded.last",
                (chore["id"], person),
            )
        else:
            return
        self.db.execute(
            "INSERT INTO assignments (chore_id, day, person) VALUES (?, ?, ?)",
            (chore["id"], day.isoformat(), person),
        )

    def plan_day(self, day: date) -> None:
        """Create the day's assignments. Idempotent; safe to call on every request."""
        if self.db.execute("SELECT 1 FROM planned_days WHERE day = ?", (day.isoformat(),)).fetchone():
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            # Fixed chores first, then shared in id order (first turns spread across kids).
            order = {"fixed": 0, "shared": 1}
            chores = sorted(
                self.db.execute(
                    "SELECT * FROM chores WHERE active = 1 AND assignment != 'pool'"
                ).fetchall(),
                key=lambda c: (order[c["assignment"]], c["id"]),
            )
            for c in chores:
                self._plan_chore(c, day)
            self.db.execute("INSERT INTO planned_days VALUES (?)", (day.isoformat(),))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def close_days_before(self, day: date) -> None:
        """End-of-day cleanup for every day before `day`.

        Scheduled chores still open expire. Pool chores never expire: one claimed
        but unfinished goes back to unclaimed for anyone to take.
        """
        start = f"{day.isoformat()}T00:00:00"
        self.db.execute(
            "UPDATE assignments SET status = 'expired' WHERE day < ? AND status IN ('open', 'rejected')"
            " AND chore_id IN (SELECT id FROM chores WHERE assignment != 'pool')",
            (day.isoformat(),),
        )
        self.db.execute(
            "UPDATE assignments SET person = NULL, claimed_at = NULL, status = 'open'"
            " WHERE person IS NOT NULL AND status IN ('open', 'rejected') AND claimed_at < ?"
            " AND chore_id IN (SELECT id FROM chores WHERE assignment = 'pool')",
            (start,),
        )

    def refresh(self, today: date) -> None:
        """Close the past, plan the days ahead. Called lazily; no cron needed."""
        self._clear_removed()  # also heals chores removed before this fix
        self.close_days_before(today)
        self.plan_through(today + timedelta(days=PLAN_AHEAD_DAYS - 1))

    def plan_through(self, last: date) -> None:
        """Plan every day from today to `last` (capped), in order so rotations run forward."""
        today = self.today()
        last = min(last, today + timedelta(days=PLAN_MAX_DAYS - 1))
        d = today
        while d <= last:
            self.plan_day(d)
            d += timedelta(days=1)

    # ------------------------------------------------------------- week chart

    def week(self, start: date, days: int = 7) -> dict:
        """Who has what, day by day: {date: {kid: [chores]}} plus who's away.
        Future days inside the planning window are planned first, so they're real."""
        end = start + timedelta(days=days - 1)
        self.plan_through(end)
        rows = self._rows(
            "a.day BETWEEN ? AND ? AND c.assignment != 'pool' AND a.person IS NOT NULL"
            " AND a.status != 'expired'", (start.isoformat(), end.isoformat()))
        claimed = self._rows(  # extras show on the day they were claimed
            "c.assignment = 'pool' AND a.person IS NOT NULL AND substr(a.claimed_at, 1, 10)"
            " BETWEEN ? AND ?", (start.isoformat(), end.isoformat()))
        for r in claimed:
            r["day"] = r["claimed_at"][:10]
        grid: dict[str, dict[str, list]] = {}
        planned_upto = self.today() + timedelta(days=PLAN_MAX_DAYS - 1)
        for i in range(days):
            d = (start + timedelta(days=i)).isoformat()
            grid[d] = {k: [] for k in self.roster.kids}
        for r in rows + claimed:
            if r["day"] in grid and r["person"] in grid[r["day"]]:
                grid[r["day"]][r["person"]].append(r)
        away = {(r["person"], r["day"]) for r in self.db.execute(
            "SELECT person, day FROM away WHERE day BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()))}
        return {
            "start": start.isoformat(), "today": self.today().isoformat(),
            "kids": list(self.roster.kids),
            "days": [{"date": d, "planned": date.fromisoformat(d) <= planned_upto,
                      "kids": {k: {"chores": grid[d][k], "away": (k, d) in away}
                               for k in self.roster.kids}} for d in grid],
        }

    def move(self, assignment_id: int, person: str, day: date) -> None:
        """A parent moves a chore to another kid and/or day (drag and drop)."""
        a = self._assignment(assignment_id)
        if a is None:
            raise ChoreError("That chore isn't there anymore.")
        if a["mode"] == "pool":
            raise ChoreError("Extras are claimed by the kids, not moved.")
        if a["status"] not in ("open", "rejected"):
            raise ChoreError("That one's already done — it can't move.")
        today = self.today()
        if date.fromisoformat(a["day"]) < today or day < today:
            raise ChoreError("Only today and later can change.")
        if day > today + timedelta(days=PLAN_MAX_DAYS - 1):
            raise ChoreError("That's too far ahead to plan.")
        if person not in self.roster.kids:
            raise ChoreError("Chores go to kids.")
        self.plan_through(day)
        if self.db.execute(
            "SELECT 1 FROM assignments WHERE chore_id = ? AND day = ? AND person = ? AND id != ?",
            (a["chore_id"], day.isoformat(), person, assignment_id)).fetchone():
            raise ChoreError(f"{a['name']} is already on that day for them.")
        self.db.execute("UPDATE assignments SET person = ?, day = ? WHERE id = ?",
                        (person, day.isoformat(), assignment_id))

    # ---------------------------------------------------------------- queries

    def _assignment(self, assignment_id: int) -> sqlite3.Row:
        row = self.db.execute(
            "SELECT a.*, c.name, c.assignment AS mode, c.pay_type, c.amount, c.frequency"
            " FROM assignments a JOIN chores c ON c.id = a.chore_id WHERE a.id = ?",
            (assignment_id,),
        ).fetchone()
        if row is None:
            raise ChoreError("That chore isn't on the list any more.")
        return row

    def _rows(self, where: str, args: tuple) -> list[dict]:
        rows = self.db.execute(
            "SELECT a.id, a.day, a.person, a.status, a.claimed_at, a.done_at, c.id AS chore_id,"
            " c.name, c.assignment AS mode, c.pay_type, c.amount, c.frequency"
            f" FROM assignments a JOIN chores c ON c.id = a.chore_id WHERE {where}"
            f" ORDER BY {CHORE_ORDER}, c.name",
            args,
        ).fetchall()
        return [dict(r) for r in rows]

    def _unfinished(self, person: str, day: date) -> tuple[int, int]:
        """(still to do, done but waiting for a parent) among today's assigned chores."""
        r = self.db.execute(
            "SELECT SUM(a.status IN ('open', 'rejected')) AS todo, SUM(a.status = 'done') AS waiting"
            " FROM assignments a JOIN chores c ON c.id = a.chore_id"
            " WHERE a.person = ? AND a.day = ? AND c.assignment != 'pool'",
            (person, day.isoformat()),
        ).fetchone()
        return r["todo"] or 0, r["waiting"] or 0

    def pool_locked(self, person: str, day: date) -> int:
        """How many of the kid's assigned chores still stand between them and the extras."""
        todo, waiting = self._unfinished(person, day)
        return todo + (waiting if EXTRAS_NEED_APPROVAL else 0)

    def kid_day(self, person: str, day: date) -> dict:
        mine = self._rows(
            "a.person = ? AND ("
            "  (c.assignment != 'pool' AND a.day = ? AND a.status != 'expired')"
            "  OR (c.assignment = 'pool' AND (a.status IN ('open', 'rejected', 'done')"
            "      OR (a.status = 'approved' AND substr(a.decided_at, 1, 10) = ?))))",
            (person, day.isoformat(), day.isoformat()),
        )
        pool = self._rows("c.assignment = 'pool' AND a.person IS NULL AND a.status = 'open'", ())
        left = self.pool_locked(person, day)
        todo, waiting = self._unfinished(person, day)
        return {
            "person": person,
            "day": day.isoformat(),
            "chores": mine,
            "pool": pool,
            "pool_locked": left > 0,
            "chores_left": left,
            "chores_todo": todo,
            "chores_waiting": waiting if EXTRAS_NEED_APPROVAL else 0,
            "balances": self.balances(person),
            "goal": self.goal(person),
        }

    def approvals(self) -> dict:
        chores = self._rows("a.status = 'done'", ())
        rewards = [dict(r) for r in self.db.execute(
            "SELECT r.id, r.person, r.cost, r.at, w.name FROM redemptions r JOIN rewards w"
            " ON w.id = r.reward_id WHERE r.status = 'pending' ORDER BY r.at").fetchall()]
        return {"chores": chores, "rewards": rewards}

    def balances(self, person: str) -> dict:
        rows = {r["currency"]: r["total"] for r in self.db.execute(
            "SELECT currency, SUM(amount) AS total FROM ledger WHERE person = ? GROUP BY currency",
            (person,))}
        pend = {r["pay_type"]: r["total"] for r in self.db.execute(
            "SELECT c.pay_type, SUM(c.amount) AS total FROM assignments a JOIN chores c ON c.id = a.chore_id"
            " WHERE a.person = ? AND a.status = 'done' GROUP BY c.pay_type",
            (person,),
        )}
        held = self.db.execute(
            "SELECT COALESCE(SUM(cost), 0) AS held FROM redemptions WHERE person = ? AND status = 'pending'",
            (person,),
        ).fetchone()["held"]
        points = rows.get("points", 0)
        return {
            "points": points,
            "money_cents": rows.get("money", 0),
            "pending_points": pend.get("points", 0),
            "pending_money_cents": pend.get("money", 0),
            "spendable_points": points - held,
        }

    # ---------------------------------------------------------------- actions

    def mark_done(self, assignment_id: int, person: str, today: date) -> None:
        a = self._assignment(assignment_id)
        if a["person"] != person:
            raise ChoreError("That chore belongs to someone else.")
        if a["mode"] != "pool" and a["day"] != today.isoformat():
            raise ChoreError("You can only check off today's chores.")
        if a["status"] not in ("open", "rejected"):
            raise ChoreError("That chore is already checked off.")
        self.db.execute("UPDATE assignments SET status = 'done', done_at = ? WHERE id = ?",
                        (self._stamp(), assignment_id))

    def undo_done(self, assignment_id: int, person: str) -> None:
        a = self._assignment(assignment_id)
        if a["person"] != person or a["status"] != "done":
            raise ChoreError("Only a checked-off chore that's waiting for a parent can be unchecked.")
        self.db.execute("UPDATE assignments SET status = 'open', done_at = NULL WHERE id = ?",
                        (assignment_id,))

    def claim(self, assignment_id: int, person: str, today: date) -> None:
        if person not in self.roster.kids:
            raise ChoreError("Only kids can claim extra chores.")
        a = self._assignment(assignment_id)
        if a["mode"] != "pool":
            raise ChoreError("Only extra chores can be claimed.")
        todo, waiting = self._unfinished(person, today)
        if todo:
            raise ChoreError(f"Finish your chores first — {todo} to go.")
        if EXTRAS_NEED_APPROVAL and waiting:
            raise ChoreError("Extras open once a parent approves today's chores.")
        open_claims = self.db.execute(
            "SELECT COUNT(*) AS n FROM assignments a JOIN chores c ON c.id = a.chore_id"
            " WHERE a.person = ? AND c.assignment = 'pool' AND a.status IN ('open', 'rejected')",
            (person,),
        ).fetchone()["n"]
        if open_claims >= MAX_OPEN_POOL_CLAIMS:
            raise ChoreError("Finish the extra chore you already claimed first.")
        # Atomic: only succeeds if still unclaimed (two kids tapping at once).
        cur = self.db.execute(
            "UPDATE assignments SET person = ?, claimed_at = ? WHERE id = ? AND person IS NULL"
            " AND status = 'open'",
            (person, self._stamp(), assignment_id),
        )
        if cur.rowcount == 0:
            raise ChoreError("Someone already claimed that one.")

    def _require_parent(self, parent: str) -> None:
        if parent not in self.roster.parents:
            raise ChoreError("A parent needs to do that.")

    def approve(self, assignment_id: int, parent: str) -> None:
        self._require_parent(parent)
        a = self._assignment(assignment_id)
        if a["status"] != "done":
            raise ChoreError("That chore isn't waiting for approval.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "UPDATE assignments SET status = 'approved', decided_by = ?, decided_at = ? WHERE id = ?",
                (parent, self._stamp(), assignment_id),
            )
            self.db.execute(
                "INSERT INTO ledger (person, currency, amount, source, ref, at) VALUES (?,?,?,?,?,?)",
                (a["person"], a["pay_type"], a["amount"], "chore", assignment_id, self._stamp()),
            )
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def reject(self, assignment_id: int, parent: str) -> None:
        self._require_parent(parent)
        a = self._assignment(assignment_id)
        if a["status"] != "done":
            raise ChoreError("That chore isn't waiting for approval.")
        self.db.execute(
            "UPDATE assignments SET status = ?, done_at = NULL, decided_by = ?, decided_at = ? WHERE id = ?",
            ("open" if REJECT_REOPENS else "rejected", parent, self._stamp(), assignment_id),
        )

    # ---------------------------------------------------------------- rewards

    def add_reward(self, name: str, cost: int, available_to: list[str]) -> int:
        name = name.strip()
        kids = [k for k in dict.fromkeys(available_to) if k in self.roster.kids]
        if not name or cost <= 0 or not kids:
            raise ChoreError("A reward needs a name, a cost and at least one kid.")
        return self.db.execute(
            "INSERT INTO rewards (name, cost, available_to) VALUES (?, ?, ?)",
            (name, cost, ",".join(kids)),
        ).lastrowid

    def rewards(self, person: str | None = None) -> list[dict]:
        rows = [dict(r) for r in self.db.execute("SELECT * FROM rewards WHERE active = 1 ORDER BY cost")]
        for r in rows:
            r["available_to"] = r["available_to"].split(",")
        if person:
            rows = [r for r in rows if person in r["available_to"]]
        return rows

    def redeem(self, reward_id: int, person: str) -> int:
        reward = self.db.execute("SELECT * FROM rewards WHERE id = ? AND active = 1", (reward_id,)).fetchone()
        if reward is None or person not in reward["available_to"].split(","):
            raise ChoreError("That reward isn't available.")
        if self.balances(person)["spendable_points"] < reward["cost"]:
            raise ChoreError("Not enough stars yet.")
        return self.db.execute(
            "INSERT INTO redemptions (reward_id, person, cost, at) VALUES (?, ?, ?, ?)",
            (reward_id, person, reward["cost"], self._stamp()),
        ).lastrowid

    def set_goal(self, person: str, reward_id: int | None) -> None:
        """The reward a kid is saving for (None clears it)."""
        if reward_id is None:
            self.db.execute("DELETE FROM goals WHERE person = ?", (person,))
            return
        if not any(r["id"] == reward_id for r in self.rewards(person)):
            raise ChoreError("That reward isn't available.")
        self.db.execute(
            "INSERT INTO goals (person, reward_id) VALUES (?, ?)"
            " ON CONFLICT(person) DO UPDATE SET reward_id = excluded.reward_id",
            (person, reward_id),
        )

    def goal(self, person: str) -> dict | None:
        """What the kid is saving for and how close they are.

        Their chosen reward if it's still available; otherwise a suggestion: the
        cheapest reward they can't afford yet (or the priciest, if they can
        afford them all). `chosen` tells the page which it is."""
        rewards = self.rewards(person)
        if not rewards:
            return None
        row = self.db.execute("SELECT reward_id FROM goals WHERE person = ?", (person,)).fetchone()
        chosen = next((r for r in rewards if row and r["id"] == row["reward_id"]), None)
        b = self.balances(person)
        have = b["spendable_points"]
        if chosen is None:
            unaffordable = [r for r in rewards if r["cost"] > have]
            target = unaffordable[0] if unaffordable else rewards[-1]  # rewards() is sorted by cost
        else:
            target = chosen
        return {
            "reward_id": target["id"],
            "name": target["name"],
            "cost": target["cost"],
            "have": have,
            "waiting": b["pending_points"],
            "chosen": chosen is not None,
            "ready": have >= target["cost"],
        }

    def decide_redemption(self, redemption_id: int, parent: str, approve: bool) -> None:
        self._require_parent(parent)
        r = self.db.execute("SELECT * FROM redemptions WHERE id = ?", (redemption_id,)).fetchone()
        if r is None or r["status"] != "pending":
            raise ChoreError("That reward isn't waiting for approval.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "UPDATE redemptions SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                ("approved" if approve else "rejected", parent, self._stamp(), redemption_id),
            )
            if approve:
                self.db.execute(
                    "INSERT INTO ledger (person, currency, amount, source, ref, at) VALUES (?,?,?,?,?,?)",
                    (r["person"], "points", -r["cost"], "reward", redemption_id, self._stamp()),
                )
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def pay_out(self, person: str, cents: int, parent: str) -> None:
        """Parent paid the kid cash: zero out (part of) their money balance."""
        self._require_parent(parent)
        if cents <= 0 or cents > self.balances(person)["money_cents"]:
            raise ChoreError("Pay-out must be between $0.01 and what they've earned.")
        self.db.execute(
            "INSERT INTO ledger (person, currency, amount, source, ref, at) VALUES (?,?,?,?,?,?)",
            (person, "money", -cents, "payout", None, self._stamp()),
        )
