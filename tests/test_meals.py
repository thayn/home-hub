"""Meal plan: dinners per day, notes, tonight + idea of the day, API."""

import asyncio
from datetime import date, timedelta
from pathlib import Path

import pytest
from home_hub.chores import connect
from home_hub.meals import MealError, MealPlan
from home_hub.recipes import Recipe, RecipeStore

MON = date(2026, 12, 7)
EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"


class NoFetch:
    async def get(self, url, limit=0):
        raise RuntimeError("no network in tests")


@pytest.fixture
def plan(tmp_path):
    conn = connect(":memory:")
    store = RecipeStore(conn, tmp_path)
    for i, t in enumerate(["Beef Stew", "Sticky Buns", "Paella", "Jambalaya"]):
        asyncio.run(store.save(Recipe(t, f"https://a.test/{i}", ["x"], ["y"]), "blog", NoFetch()))
    return MealPlan(conn, store)


def rid(plan, title):
    return next(r["id"] for r in plan.recipes.list() if r["title"] == title)


def test_week_with_recipe_and_note(plan):
    plan.plan(MON, rid(plan, "Paella"))
    plan.plan(MON + timedelta(2), note="  Pizza night ")
    days = plan.days(MON, 7)
    assert [d["date"] for d in days][:2] == ["2026-12-07", "2026-12-08"]
    assert days[0]["title"] == "Paella" and days[0]["recipe"]["title"] == "Paella"
    assert days[1]["title"] is None
    assert days[2] == {"date": "2026-12-09", "title": "Pizza night", "recipe": None}


def test_replace_and_clear(plan):
    plan.plan(MON, rid(plan, "Paella"))
    plan.plan(MON, note="Leftovers")
    assert plan.day(MON)["title"] == "Leftovers" and plan.day(MON)["recipe"] is None
    plan.clear(MON)
    assert plan.day(MON)["title"] is None


def test_needs_exactly_one_of_recipe_or_note(plan):
    with pytest.raises(MealError):
        plan.plan(MON)
    with pytest.raises(MealError):
        plan.plan(MON, note="   ")
    with pytest.raises(MealError):
        plan.plan(MON, 1, note="both")
    with pytest.raises(MealError):
        plan.plan(MON, 999)


def test_deleting_a_recipe_keeps_the_dinner_name(plan):
    r = rid(plan, "Beef Stew")
    plan.plan(MON, r)
    plan.recipes.delete(r)
    d = plan.day(MON)
    assert d["title"] == "Beef Stew" and d["recipe"] is None


def test_tonight_planned_or_idea(plan):
    t = plan.tonight(MON)
    assert t["planned"] is None and t["idea"]["title"]
    plan.plan(MON, note="Tacos")
    t = plan.tonight(MON)
    assert t["planned"]["title"] == "Tacos" and t["idea"] is None


def test_idea_is_steady_and_skips_recent(plan):
    assert plan.idea(MON) == plan.idea(MON)  # same all day
    picks = {plan.idea(MON + timedelta(i))["title"] for i in range(20)}
    assert len(picks) > 1  # changes day to day
    plan.plan(MON - timedelta(3), rid(plan, "Beef Stew"))  # cooked recently
    plan.plan(MON + timedelta(2), rid(plan, "Sticky Buns"))  # already coming up
    plan.plan(MON - timedelta(5), rid(plan, "Paella"))
    assert all(plan.idea(MON + timedelta(i))["title"] == "Jambalaya" for i in range(7))
    plan.plan(MON - timedelta(1), rid(plan, "Jambalaya"))  # everything recent: still an idea
    assert plan.idea(MON) is not None


def test_idea_without_recipes(tmp_path):
    conn = connect(":memory:")
    assert MealPlan(conn, RecipeStore(conn, tmp_path)).idea(MON) is None


def test_api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from home_hub import config

    monkeypatch.setenv("HOUSEHOLD_FILE", str(EXAMPLE))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("DB_FILE", str(tmp_path / "hub.sqlite"))
    config.get_settings.cache_clear()
    from home_hub.main import app

    with TestClient(app) as c:
        today = date.fromisoformat(c.get("/api/meals").json()["today"])
        assert c.put(f"/api/meals/{today}", json={"note": "Tacos"}).json()["title"] == "Tacos"
        assert c.get("/api/meals/tonight").json()["planned"]["title"] == "Tacos"
        body = c.get(f"/api/meals?start={today}&days=3").json()
        assert len(body["days"]) == 3 and body["days"][0]["title"] == "Tacos"
        assert c.put(f"/api/meals/{today}", json={}).status_code == 422
        assert c.put(f"/api/meals/{today - timedelta(days=5)}", json={"note": "x"}).status_code == 422
        assert c.delete(f"/api/meals/{today}").json() == {"ok": True}
        assert c.get("/api/meals/tonight").json() == {"date": today.isoformat(), "planned": None,
                                                       "idea": None}


def _save(plan, title, ingredients, i):
    asyncio.run(plan.recipes.save(Recipe(title, f"https://b.test/{i}", ingredients, ["Cook."]),
                                  "blog", NoFetch()))
    return rid(plan, title)


def test_week_shopping_merges_flags_and_sorts(plan):
    tacos = _save(plan, "Tacos", ["1 lb ground beef", "8 tortillas", "Salt and pepper to taste",
                                  "1 onion, diced"], 10)
    chili = _save(plan, "Chili", ["2 lb ground beef", "1 large onion, chopped", "Kosher salt"], 11)
    plan.plan(MON, tacos)
    plan.plan(MON + timedelta(1), note="Pizza night")
    plan.plan(MON + timedelta(2), chili)
    plan.plan(MON + timedelta(9), rid(plan, "Paella"))  # outside the week
    items = plan.shopping(MON, 7, on_list={"tortillas ", "Milk"})
    by = {i["name"]: i for i in items}
    assert set(by) == {"Ground beef", "Tortillas", "Salt and pepper", "Onion", "Kosher salt"}
    assert by["Ground beef"]["recipes"] == ["Tacos", "Chili"]  # once, both dinners
    assert by["Kosher salt"]["staple"] and by["Salt and pepper"]["staple"]
    assert by["Tortillas"]["already"] and not by["Onion"]["already"]
    # to buy first, then staples, then what's already on the list
    assert [i["name"] for i in items] == ["Ground beef", "Onion", "Kosher salt", "Salt and pepper",
                                          "Tortillas"]


def test_week_shopping_empty_plan(plan):
    assert plan.shopping(MON, 7, set()) == []
