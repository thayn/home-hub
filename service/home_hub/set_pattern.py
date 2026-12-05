"""Set a parent's unlock pattern from the container's shell.

    python -m home_hub.set_pattern dad

Run it as the `hub` user from the repo folder; it takes effect immediately. You'll
be asked for the pattern as dot numbers like a phone keypad, e.g. 1-5-9-6::

    1 2 3
    4 5 6
    7 8 9

First-time setup lives here (not in the web UI) so nobody can claim an unset
parent's pattern from the kitchen screen. After that, an unlocked parent can
change their own pattern from the hub.
"""

from __future__ import annotations

import getpass
import re
import sys
from pathlib import Path

from .auth import AuthError, ParentLock
from .chores import connect
from .config import get_settings
from .household import load_household


def parse(text: str) -> list[int]:
    digits = re.findall(r"[1-9]", text)
    return [int(d) - 1 for d in digits]


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    person = argv[0].lower()
    s = get_settings()
    h = load_household(s.household_file)
    parents = tuple(p.id for p in h.people.values() if p.role == "parent")
    if person not in parents:
        print(f"{person!r} isn't a parent in {s.household_file}. Parents: {', '.join(parents)}")
        return 1
    Path(s.db_file).parent.mkdir(parents=True, exist_ok=True)
    lock = ParentLock(connect(s.db_file), parents)
    first = parse(getpass.getpass("Pattern (e.g. 1-5-9-6): "))
    again = parse(getpass.getpass("Same pattern again: "))
    if first != again:
        print("Those didn't match. Nothing changed.")
        return 1
    try:
        lock.set_pattern(person, first)
    except AuthError as exc:
        print(f"{exc} Nothing changed.")
        return 1
    print(f"Pattern saved for {h.people[person].name}. It works on the hub right away.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
