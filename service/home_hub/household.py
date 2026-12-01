"""Family domain model v0: people, groups, calendars, shopping lists, attribution.

Loaded from `household.toml` (git-ignored; see `household.example.toml`).
Attribution is deterministic and stateless:

1. Hashtags in the event title or description (``#isaac``, ``#kids``, ``#all``).
2. Otherwise, a calendar that covers exactly one person attributes to them.
3. Otherwise the event is family-wide (visible to everyone, attributed to no one).

Manual tags (tapping faces on the hub) and inferred tags come later and will
need a database; nothing here does.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

TAG_RE = re.compile(r"(?<![\w#])#([A-Za-z][\w-]*)")


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    role: str  # "parent" | "child"
    color: str


@dataclass(frozen=True)
class Calendar:
    entity_id: str
    name: str
    covers: tuple[str, ...] = ()
    visibility: str = "family"  # family | parents | private | busy-only


@dataclass(frozen=True)
class ShoppingList:
    id: str  # url-safe slug of the name
    name: str
    entity_id: str
    default: bool = False


@dataclass
class Household:
    family_name: str
    people: dict[str, Person]
    groups: dict[str, tuple[str, ...]]
    calendars: dict[str, Calendar]
    lists: dict[str, ShoppingList] = field(default_factory=dict)
    tags: dict[str, tuple[str, ...]] = field(init=False)

    def __post_init__(self) -> None:
        # Every person and group is addressable by a hashtag of its id.
        tags: dict[str, tuple[str, ...]] = {pid: (pid,) for pid in self.people}
        for gid, members in self.groups.items():
            tags[gid] = members
        self.tags = tags

    def tags_in(self, *texts: str) -> tuple[str, ...]:
        """Person ids named by known hashtags in the given texts, in roster order."""
        found: set[str] = set()
        for text in texts:
            for raw in TAG_RE.findall(text or ""):
                found.update(self.tags.get(raw.lower(), ()))
        return tuple(pid for pid in self.people if pid in found)

    def strip_tags(self, text: str) -> str:
        """Remove known hashtags from display text; leave other #words alone."""

        def repl(m: re.Match[str]) -> str:
            return "" if m.group(1).lower() in self.tags else m.group(0)

        return re.sub(r"\s{2,}", " ", TAG_RE.sub(repl, text or "")).strip()

    def attribute(self, calendar_id: str, title: str, description: str) -> tuple[tuple[str, ...], str]:
        """Return (person ids, source) for an event. Empty ids = family-wide."""
        tagged = self.tags_in(title, description)
        if tagged:
            return tagged, "hashtag"
        cal = self.calendars.get(calendar_id)
        if cal and len(cal.covers) == 1:
            return cal.covers, "calendar"
        return (), "family"


def load_household(path: str | Path) -> Household:
    data = tomllib.loads(Path(path).read_text())
    people = {
        p["id"].lower(): Person(p["id"].lower(), p["name"], p.get("role", "child"), p["color"])
        for p in data.get("people", [])
    }
    groups = {
        gid.lower(): tuple(m.lower() for m in members)
        for gid, members in data.get("groups", {}).items()
    }
    for gid, members in groups.items():
        unknown = [m for m in members if m not in people]
        if unknown:
            raise ValueError(f"group {gid!r} names unknown people: {unknown}")
    calendars = {}
    for c in data.get("calendars", []):
        covers_raw: list[str] = []
        for x in (x.lower() for x in c.get("covers", [])):
            # Accept group names too ("all", "kids") and expand them.
            covers_raw.extend(groups.get(x, (x,)))
        covers = tuple(pid for pid in people if pid in covers_raw)
        unknown = [x for x in covers_raw if x not in people]
        if unknown:
            raise ValueError(f"calendar {c['entity_id']!r} covers unknown people: {unknown}")
        calendars[c["entity_id"]] = Calendar(
            c["entity_id"], c.get("name", c["entity_id"]), covers, c.get("visibility", "family")
        )
    lists: dict[str, ShoppingList] = {}
    for item in data.get("lists", []):
        lid = re.sub(r"[^a-z0-9]+", "-", item["name"].lower()).strip("-")
        if lid in lists:
            raise ValueError(f"duplicate list name {item['name']!r}")
        lists[lid] = ShoppingList(lid, item["name"], item["entity_id"], bool(item.get("default")))
    if sum(sl.default for sl in lists.values()) > 1:
        raise ValueError("only one list can be the default")
    return Household(data.get("family_name", "Family"), people, groups, calendars, lists)
