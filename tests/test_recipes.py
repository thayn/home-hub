"""Recipe cards: parsing, store/search, fetch guard, finder and blog import. No network."""

import asyncio
import io
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest
import respx
from home_hub import import_recipes, recipes
from home_hub.recipes import (
    MAX_SEARCHES,
    Fetcher,
    Page,
    Recipe,
    RecipeError,
    RecipeFinder,
    RecipeStore,
    page_text,
    parse_structured,
)
from PIL import Image


def run(c):
    return asyncio.run(c)


def png(w=1600, h=1200) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 120, 40)).save(b, "PNG")
    return b.getvalue()


def ld_page(name, ingredients, steps, image="/img/cookie.jpg", extra=""):
    data = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "name": "x"},
        {"@type": ["Recipe"], "name": name, "recipeIngredient": ingredients,
         "recipeInstructions": steps, "image": [{"@type": "ImageObject", "url": image}],
         "recipeYield": ["24", "24 cookies"], "totalTime": "PT1H15M"}]}
    return (f'<html><head><script type="application/ld+json">{json.dumps(data)}</script>'
            f'{extra}</head><body>story…</body></html>')


PROSE = """<html><head><meta property="og:image" content="https://blog.test/top.jpg"></head>
<body><nav>Home | About</nav><script>var ads=1;</script>
<p>Growing up in the Rockies…</p><p><b>Shepherd's Pie</b></p>
<ul><li>1 lb – Ground lamb</li><li>2 – Carrots</li></ul><p>Brown the lamb.</p>
<p>Top with potatoes and bake.</p></body></html>"""


# ------------------------------------------------------------------ parsing


def test_structured_recipe_from_json_ld():
    steps = [{"@type": "HowToSection", "name": "Dough", "itemListElement": [
        {"@type": "HowToStep", "text": "Cream the butter &amp; sugar."},
        {"@type": "HowToStep", "text": "<b>Add</b> the eggs."}]},
        {"@type": "HowToStep", "text": "Bake 10 minutes."}]
    r = parse_structured(ld_page("Chocolate Chip Cookies", ["1 cup butter", "2 eggs"], steps),
                         "https://www.cookies.test/best")
    assert r.title == "Chocolate Chip Cookies" and r.site == "cookies.test"
    assert r.steps == ["Dough:", "Cream the butter & sugar.", "Add the eggs.", "Bake 10 minutes."]
    assert r.image_url == "https://www.cookies.test/img/cookie.jpg"
    assert r.servings == "24" and r.total_time == "1 hr 15 min"


def test_page_without_recipe_data_is_none():
    assert parse_structured(PROSE, "https://blog.test/p") is None
    assert parse_structured(ld_page("Empty", [], ["x"]), "https://a.test") is None


def test_page_text_drops_scripts_and_nav():
    t = page_text(PROSE)
    assert "ads" not in t and "About" not in t
    assert "- 1 lb – Ground lamb" in t and "Brown the lamb." in t


# -------------------------------------------------------------------- store


class FakeFetcher:
    def __init__(self, pages=None, images=None):
        self.pages = pages or {}
        self.images = images or {}
        self.got = []

    async def get(self, url, limit=0):
        self.got.append(url)
        if url in self.images:
            return Page(url, self.images[url])
        if url in self.pages:
            return Page(url, self.pages[url].encode())
        raise RecipeError("blocked")


@pytest.fixture
def store(tmp_path):
    return RecipeStore(sqlite3.connect(":memory:", isolation_level=None), tmp_path / "img")


def _row_factory(store):
    store.db.row_factory = sqlite3.Row
    return store


def recipe(title, ingredients, url, image=None):
    return Recipe(title=title, source_url=url, ingredients=ingredients, steps=["Cook it."],
                  image_url=image)


def test_save_search_delete(store):
    _row_factory(store)
    f = FakeFetcher(images={"https://a.test/i.jpg": png()})
    r = run(store.save(recipe("Beef Bourguignon Stew", ["3 lb beef chuck roast", "1 cup red wine"],
                              "https://a.test/1", "https://a.test/i.jpg"), "blog", f))
    run(store.save(recipe("Pear Pecan Sticky Buns", ["4 pears", "1 cup pecans"], "https://a.test/2"),
                   "blog", f))
    assert r["image"].startswith("/api/recipes/images/") and r["ingredients"][0].startswith("3 lb")
    img = store.image_dir / r["image"].rsplit("/", 1)[1]
    with Image.open(img) as im:
        assert max(im.size) == recipes.IMAGE_MAX_PX and im.format == "JPEG"
    assert [x["title"] for x in store.list("chuck")] == ["Beef Bourguignon Stew"]  # by ingredient
    assert [x["title"] for x in store.list("pec")] == ["Pear Pecan Sticky Buns"]  # prefix
    assert store.list("beef pecans") == []  # every word must match
    assert store.list('"; DROP') == []  # odd input is just words
    assert len(store.list()) == 2
    # saving the same page again keeps one card
    run(store.save(recipe("Beef again", ["x"], "https://a.test/1"), "web", f))
    assert len(store.list()) == 2
    assert store.delete(r["id"]) and not img.exists()
    assert store.list("chuck") == []


def test_card_without_image_is_fine(store):
    _row_factory(store)
    r = run(store.save(recipe("Toast", ["bread"], "https://a.test/t", "https://gone.test/x.jpg"),
                       "link", FakeFetcher()))
    assert r["image"] is None


# ----------------------------------------------------------------- fetching


@respx.mock
def test_fetch_refuses_home_network(monkeypatch):
    monkeypatch.setattr(recipes, "_public_host", lambda h: h != "192.168.68.54")
    respx.get("https://evil.test/r").mock(return_value=httpx.Response(
        302, headers={"location": "http://192.168.68.54/api/states"}))
    f = Fetcher()
    with pytest.raises(RecipeError, match="home network"):
        run(f.get("http://192.168.68.54/api/"))
    with pytest.raises(RecipeError, match="home network"):  # via a redirect, too
        run(f.get("https://evil.test/r"))
    with pytest.raises(RecipeError):
        run(f.get("file:///etc/passwd"))


@respx.mock
def test_fetch_limits_size(monkeypatch):
    monkeypatch.setattr(recipes, "_public_host", lambda h: True)
    respx.get("https://big.test/").mock(return_value=httpx.Response(200, content=b"x" * 5000))
    with pytest.raises(RecipeError, match="too large"):
        run(Fetcher().get("https://big.test/", limit=1000))


# ------------------------------------------------------------------- finder


def search_resp(urls):
    results = [NS(type="web_search_result", url=u, title=f"T {i}") for i, u in enumerate(urls)]
    return NS(content=[NS(type="server_tool_use", id="s1", name="web_search", input={"query": "q"}),
                       NS(type="web_search_tool_result", tool_use_id="s1", content=results),
                       NS(type="text", text="Here are some.")],
              usage=NS(input_tokens=10, output_tokens=5))


def card_resp(is_recipe=True, title="Shepherd's Pie"):
    card = {"is_recipe": is_recipe, "title": title, "servings": "6", "total_time": "", "notes": "",
            "ingredients": ["1 lb ground lamb", "2 carrots"] if is_recipe else [],
            "steps": ["Brown the lamb.", "Top with potatoes and bake."] if is_recipe else []}
    return NS(content=[NS(type="text", text=json.dumps(card))],
              usage=NS(input_tokens=900, output_tokens=200))


class FakeClaude:
    def __init__(self, search_urls, is_recipe=True):
        self.search_urls = search_urls
        self.is_recipe = is_recipe
        self.calls = []
        self.messages = self

    async def create(self, **kw):
        self.calls.append(kw)
        if any(t.get("name") == "web_search" for t in kw.get("tools", [])):
            return search_resp(self.search_urls)
        assert "tool_choice" not in kw and "tools" not in kw  # this model rejects forced tools
        assert kw["output_config"]["format"]["type"] == "json_schema"
        assert "<page>" in kw["messages"][0]["content"]
        return card_resp(self.is_recipe)


def ld(name):
    return ld_page(name, ["1 cup flour"], [{"@type": "HowToStep", "text": "Mix."}])


def test_find_uses_page_data_and_skips_video_sites(store):
    _row_factory(store)
    urls = ["https://www.youtube.com/watch?v=1", "https://a.test/1", "https://a.test/2",
            "https://a.test/3", "https://b.test/1", "https://c.test/1", "https://d.test/down",
            "https://e.test/prose"]
    pages = {u: ld(f"Cookies {i}") for i, u in enumerate(urls[1:6])}
    pages["https://e.test/prose"] = PROSE  # enough cards already: never sent to Claude
    claude = FakeClaude(urls)
    fetch = FakeFetcher(pages)
    usage = []
    f = RecipeFinder(claude, "m", fetch, store, on_usage=usage.append)
    out = run(f.find("chocolate chip cookies"))
    assert [c["site"] for c in out] == ["a.test", "a.test", "b.test", "c.test"]  # ≤2 per site
    assert len(claude.calls) == 1  # pages had recipe data; Claude only searched
    assert "https://www.youtube.com/watch?v=1" not in fetch.got
    assert usage and all(c["saved"] is False for c in out)
    saved = run(f.save(out[0]["id"]))
    assert saved["title"] == "Cookies 0" and saved["origin"] == "web"
    assert run(f.find("chocolate chip cookies"))[0]["saved"] is True


def test_find_reads_prose_pages_only_when_short(store):
    _row_factory(store)
    urls = ["https://a.test/1", "https://blog.test/pie", "https://blog.test/about"]
    claude = FakeClaude(urls)
    f = RecipeFinder(claude, "m", FakeFetcher({urls[0]: ld("Cookies"), urls[1]: PROSE,
                                               urls[2]: PROSE}), store)
    out = run(f.find("pie"))
    assert [c["title"] for c in out] == ["Cookies", "Shepherd's Pie", "Shepherd's Pie"]
    assert out[1]["image"] == "https://blog.test/top.jpg"  # page's main image


def test_save_unknown_result_expires(store):
    f = RecipeFinder(FakeClaude([]), "m", FakeFetcher(), store)
    with pytest.raises(RecipeError):
        run(f.save("nope"))


def test_garbled_reply_is_not_a_recipe():
    class Cut:
        def __init__(self):
            self.messages = self

        async def create(self, **kw):
            return NS(content=[NS(type="text", text='{"is_recipe": true, "title": "Ha')], usage=None)

    assert run(recipes.extract_with_claude(Cut(), "m", "text", "https://a.test")) is None


def test_link_with_no_recipe(store):
    _row_factory(store)
    f = RecipeFinder(FakeClaude([], is_recipe=False), "m",
                     FakeFetcher({"https://blog.test/about": PROSE}), store)
    with pytest.raises(RecipeError, match="Couldn't find"):
        run(f.from_link("https://blog.test/about"))


# ------------------------------------------------------------------- import

BLOG = "https://blog.test"


def wp_post(i, title):
    return {"id": i, "link": f"{BLOG}/?p={i}", "title": {"rendered": title},
            "content": {"rendered": f"<p>{title}</p><ul><li>1 cup x</li></ul><p>Cook.</p>"},
            "jetpack_featured_media_url": f"{BLOG}/img/{i}.jpg"}


class ImportClaude:
    messages = None

    def __init__(self):
        self.messages = self
        self.calls = 0

    async def create(self, **kw):
        self.calls += 1
        title = kw["messages"][0]["content"].split("Title: ")[1].split("\n")[0]
        return card_resp(is_recipe=not title.startswith("Trip"), title=title)


@respx.mock
def test_blog_import_saves_recipes_and_is_rerunnable(store):
    _row_factory(store)

    def page(request):
        p = int(request.url.params["page"])
        if p == 1:
            return httpx.Response(200, json=[wp_post(1, "Beef Stew"), wp_post(2, "Trip to Moab")])
        if p == 2:
            return httpx.Response(200, json=[wp_post(3, "Sticky Buns")])
        return httpx.Response(400, json={"code": "rest_post_invalid_page_number"})

    route = respx.get(f"{BLOG}/").mock(side_effect=page)
    fetch = FakeFetcher(images={f"{BLOG}/img/1.jpg": png(400, 300)})
    claude = ImportClaude()

    async def go():
        async with httpx.AsyncClient() as http:
            return await import_recipes.run(BLOG, claude, "m", store, fetch, http, log=lambda *_: None)

    counts = run(go())
    assert counts == {"posts": 3, "saved": 2, "not_recipe": 1, "skipped": 0, "failed": 0}
    assert route.calls[0].request.url.params["rest_route"] == "/wp/v2/posts"
    titles = {r["title"]: r for r in store.list()}
    assert set(titles) == {"Beef Stew", "Sticky Buns"}
    assert titles["Beef Stew"]["image"] and titles["Sticky Buns"]["image"] is None
    assert store.get(titles["Beef Stew"]["id"])["origin"] == "blog"
    calls = claude.calls
    counts = run(go())  # second run: nothing new, no Claude calls
    assert counts["skipped"] == 3 and claude.calls == calls


# ---------------------------------------------------------------------- API


def test_api_lists_and_reports_find_off(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from home_hub import config

    monkeypatch.setenv("HOUSEHOLD_FILE", str(__import__("pathlib").Path(__file__).resolve()
                                             .parents[1] / "household.example.toml"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("DB_FILE", str(tmp_path / "hub.sqlite"))
    config.get_settings.cache_clear()
    from home_hub.main import app

    with TestClient(app) as c:
        assert c.get("/api/recipes").json() == {"recipes": [], "can_find": False}
        assert c.post("/api/recipes/find", json={"query": "cookies"}).status_code == 503
        assert c.get("/api/recipes/images/..%2F..%2Fhub.sqlite").status_code == 404
        assert c.get("/api/recipes/99").status_code == 404


def test_cards_carry_shopping_names(store):
    _row_factory(store)
    r = run(store.save(recipe("Pie", ["Filling:", "2 carrots, diced", "1 lb – Ground lamb"],
                              "https://a.test/pie"), "blog", FakeFetcher()))
    assert r["shop"] == [None, "Carrots", "Ground lamb"]
    assert len(r["shop"]) == len(r["ingredients"])


class PagedClaude(FakeClaude):
    """Each web search returns the next batch of URLs."""

    def __init__(self, batches):
        super().__init__([])
        self.batches = batches

    async def create(self, **kw):
        if any(t.get("name") == "web_search" for t in kw.get("tools", [])):
            self.search_urls = self.batches.pop(0) if self.batches else []
        return await super().create(**kw)


def test_find_more_pages_through_hits_then_searches_again(store):
    _row_factory(store)
    first = [f"https://s{i}.test/r" for i in range(7)]
    second = first[:2] + [f"https://t{i}.test/r" for i in range(4)]  # 2 repeats
    pages = {u: ld(f"Soup {u}") for u in first + second}
    claude = PagedClaude([first, second])
    f = RecipeFinder(claude, "m", FakeFetcher(pages), store)

    p1 = run(f.find_page("Soup"))
    assert len(p1["results"]) == 5 and p1["more"] and len(claude.calls) == 1
    p2 = run(f.find_page("soup ", more=True))  # same topic, any spacing or case
    assert len(p2["results"]) == 5 and len(claude.calls) == 2  # 2 left over + new search
    assert "s0.test" in claude.calls[1]["messages"][0]["content"]  # told what we have
    shown = [r["source_url"] for r in p1["results"] + p2["results"]]
    assert len(set(shown)) == 10  # never the same page twice
    p3 = run(f.find_page("soup", more=True))
    assert len(p3["results"]) == 1  # last new one; the third search finds nothing new
    p4 = run(f.find_page("soup", more=True))
    assert p4 == {"results": [], "more": False} and len(claude.calls) == 3


def test_new_search_starts_the_topic_over(store):
    _row_factory(store)
    urls = [f"https://s{i}.test/r" for i in range(3)]
    claude = PagedClaude([urls, urls])
    f = RecipeFinder(claude, "m", FakeFetcher({u: ld("Stew") for u in urls}), store)
    assert len(run(f.find_page("stew"))["results"]) == 3
    assert len(run(f.find_page("stew"))["results"]) == 3  # not more=True: same results again


def test_find_stops_after_max_searches(store):
    _row_factory(store)
    batches = [[f"https://b{n}x{i}.test/r" for i in range(2)] for n in range(9)]
    pages = {u: ld("Pie") for b in batches for u in b}
    claude = PagedClaude(batches)
    f = RecipeFinder(claude, "m", FakeFetcher(pages), store)
    p = run(f.find_page("pie"))
    while p["more"]:
        p = run(f.find_page("pie", more=True))
    assert len(claude.calls) == MAX_SEARCHES


# ------------------------------------------------------------- family recipes


def test_add_family_recipe_from_toml(store, tmp_path):
    from home_hub.add_recipe import add, load
    from PIL import Image

    _row_factory(store)
    Image.new("RGB", (1600, 1200), (200, 150, 90)).save(tmp_path / "pancakes.png")
    f = tmp_path / "pancakes.toml"
    f.write_text('title = "Paper-thin Pancakes"\nimage = "pancakes.png"\n'
                 'ingredients = ["3/4 cup flour", "4 eggs", "To serve:", "Strawberry jam"]\n'
                 'steps = ["Mix.", "Cook both sides."]\nnotes = "Roll them up."\n')
    recipe, image = load(f)
    assert recipe.source_url == "family:paper-thin-pancakes" and recipe.site == "Family recipe"
    card, new = run(add(store, FakeFetcher({}), recipe, image, tmp_path))
    assert new and card["origin"] == "family" and card["ingredients"][2] == "To serve:"
    assert card["image"] and len(list(store.image_dir.iterdir())) == 1
    assert run(add(store, FakeFetcher({}), *load(f), tmp_path))[1] is False  # already there
    f.write_text(f.read_text().replace("Roll them up.", "Roll them up tight."))
    card, new = run(add(store, FakeFetcher({}), *load(f), tmp_path, replace=True))
    assert new and card["notes"] == "Roll them up tight."
    assert len(store.list()) == 1 and len(list(store.image_dir.iterdir())) == 1


def test_family_recipe_needs_the_basics(tmp_path):
    from home_hub.add_recipe import load

    f = tmp_path / "r.toml"
    f.write_text('title = "Toast"\ningredients = ["bread"]\n')
    with pytest.raises(RecipeError, match="steps"):
        load(f)
    assert load(Path(__file__).parents[1] / "recipe.example.toml")[0].title
