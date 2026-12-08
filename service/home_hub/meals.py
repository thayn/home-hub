"""Meal plan: one dinner per day, either a saved recipe or a plain note
("Leftovers", "Pizza night"). Plain code, no AI.

Also picks the "recipe of the day" idea shown on Home when tonight isn't
planned: a steady pick for the day (the same all day on every screen), drawn
from recipes that haven't been planned in the last couple of weeks.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date, timedelta

from .recipes import RecipeStore
from .shopping import shopping_name

IDEA_FRESH_DAYS = 14  # an idea skips recipes planned within this many days
# Usually already in the pantry: listed for the week but left unticked.
STAPLES = {"salt", "kosher salt", "sea salt", "pepper", "black pepper", "salt and pepper",
           "water", "ice", "olive oil", "vegetable oil", "oil", "cooking spray", "sugar",
           "all-purpose flour", "flour", "baking soda", "baking powder", "vanilla extract"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meal_plan (
    day       TEXT PRIMARY KEY,                 -- YYYY-MM-DD; dinner
    recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
    title     TEXT NOT NULL                     -- recipe title at planning time, or the note
);
"""


class MealError(Exception):
    """Safe to show on the panel."""


class MealPlan:
    def __init__(self, conn: sqlite3.Connection, recipes: RecipeStore):
        self.db = conn
        self.recipes = recipes
        conn.executescript(SCHEMA)

    def _entry(self, day: date, row: sqlite3.Row | None) -> dict:
        e = {"date": day.isoformat(), "title": None, "recipe": None}
        if row is None:
            return e
        e["title"] = row["title"]
        if row["recipe_id"] is not None:
            r = self.recipes.get(row["recipe_id"])
            if r:
                e["title"] = r["title"]
                e["recipe"] = {k: r[k] for k in ("id", "title", "site", "total_time", "image")}
        return e

    def days(self, start: date, count: int = 7) -> list[dict]:
        rows = {r["day"]: r for r in self.db.execute(
            "SELECT * FROM meal_plan WHERE day BETWEEN ? AND ?",
            (start.isoformat(), (start + timedelta(days=count - 1)).isoformat()))}
        return [self._entry(d, rows.get(d.isoformat()))
                for d in (start + timedelta(days=i) for i in range(count))]

    def day(self, d: date) -> dict:
        return self.days(d, 1)[0]

    def plan(self, d: date, recipe_id: int | None = None, note: str | None = None) -> dict:
        """Set a day's dinner to a saved recipe or a short note (replaces what was there)."""
        if (recipe_id is None) == (not (note or "").strip()):
            raise MealError("Pick a recipe or type what's for dinner.")
        if recipe_id is not None:
            r = self.recipes.get(recipe_id)
            if r is None:
                raise MealError("That recipe isn't saved anymore.")
            title = r["title"]
        else:
            title = note.strip()[:80]
        self.db.execute(
            "INSERT INTO meal_plan (day, recipe_id, title) VALUES (?, ?, ?)"
            " ON CONFLICT (day) DO UPDATE SET recipe_id = excluded.recipe_id, title = excluded.title",
            (d.isoformat(), recipe_id, title))
        return self.day(d)

    def shopping(self, start: date, days: int, on_list: set[str]) -> list[dict]:
        """What the planned recipes need, once each: the shopping name, which dinners need
        it, whether it's a pantry staple, and whether it's already on the list (by name)."""
        have = {n.strip().lower() for n in on_list}
        out: dict[str, dict] = {}
        for e in self.days(start, days):
            if not e["recipe"]:
                continue
            r = self.recipes.get(e["recipe"]["id"])
            for line in r["ingredients"]:
                name = shopping_name(line)
                if not name:
                    continue
                key = name.lower()
                item = out.setdefault(key, {"name": name, "recipes": [], "staple": key in STAPLES,
                                            "already": key in have})
                if r["title"] not in item["recipes"]:
                    item["recipes"].append(r["title"])
        return sorted(out.values(), key=lambda i: (i["already"], i["staple"], i["name"].lower()))

    def clear(self, d: date) -> None:
        self.db.execute("DELETE FROM meal_plan WHERE day = ?", (d.isoformat(),))

    def idea(self, today: date) -> dict | None:
        """Today's suggestion: steady for the day, skipping recently planned recipes."""
        ids = [r["id"] for r in self.db.execute("SELECT id FROM recipes ORDER BY id")]
        if not ids:
            return None
        recent = {r["recipe_id"] for r in self.db.execute(
            "SELECT recipe_id FROM meal_plan WHERE recipe_id IS NOT NULL AND day BETWEEN ? AND ?",
            ((today - timedelta(days=IDEA_FRESH_DAYS)).isoformat(),
             (today + timedelta(days=7)).isoformat()))}
        pool = [i for i in ids if i not in recent] or ids
        n = int(hashlib.sha1(today.isoformat().encode()).hexdigest(), 16)
        r = self.recipes.get(pool[n % len(pool)])
        return {k: r[k] for k in ("id", "title", "site", "total_time", "image")}

    def tonight(self, today: date) -> dict:
        planned = self.day(today)
        return {"date": today.isoformat(),
                "planned": planned if planned["title"] else None,
                "idea": None if planned["title"] else self.idea(today)}
