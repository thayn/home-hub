"""Add a family recipe from a small TOML file.

Run in the container (as the hub user):

    .venv/bin/python -m home_hub.add_recipe pannekaker.toml
    .venv/bin/python -m home_hub.add_recipe pannekaker.toml --replace   # after editing it

See recipe.example.toml for the layout. `image` is a web address (fetched and shrunk
like any recipe photo) or a picture file next to the TOML. A line ending in ":" in
the ingredients ("To serve:") shows as a small heading. No Claude call is made.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

from . import chores
from .config import get_settings
from .recipes import Fetcher, Recipe, RecipeError, RecipeStore, _shrink

SITE = "Family recipe"


def _lines(v: Any, field: str) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise RecipeError(f"`{field}` should be a list of lines, like [\"1 cup flour\", ...]")
    return [x.strip() for x in v if x.strip()]


def load(path: Path) -> tuple[Recipe, str | None]:
    """The recipe in a TOML file, and its image (a web address or a file path)."""
    try:
        d = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RecipeError(f"Couldn't read {path}: {exc}") from exc
    title = str(d.get("title", "")).strip()
    if not title:
        raise RecipeError("The recipe needs a `title`.")
    ingredients = _lines(d.get("ingredients", []), "ingredients")
    steps = _lines(d.get("steps", []), "steps")
    if not ingredients or not steps:
        raise RecipeError("The recipe needs `ingredients` and `steps`.")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    recipe = Recipe(
        title=title,
        source_url=str(d.get("source", "")).strip() or f"family:{slug}",
        ingredients=ingredients,
        steps=steps,
        servings=str(d.get("servings", "")).strip(),
        total_time=str(d.get("time", "")).strip(),
        notes=str(d.get("notes", "")).strip(),
        site=str(d.get("site", "")).strip() or SITE,
    )
    image = str(d.get("image", "")).strip() or None
    return recipe, image


async def add(store: RecipeStore, fetcher: Fetcher, recipe: Recipe, image: str | None,
              base: Path, replace: bool = False) -> tuple[dict, bool]:
    """Save it; returns (card, whether it was new). With replace, an older copy goes first."""
    old = store.db.execute("SELECT id FROM recipes WHERE source_url = ?",
                           (recipe.source_url,)).fetchone()
    if old and not replace:
        return store.get(old["id"]), False
    if old:
        store.delete(old["id"])
    jpeg = None
    if image and not re.match(r"^https?://", image, re.IGNORECASE):
        jpeg = await asyncio.to_thread(_shrink, (base / image).expanduser().read_bytes())
    else:
        recipe.image_url = image
    return await store.save(recipe, "family", fetcher, image_jpeg=jpeg), True


async def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file", type=Path, help="The recipe's TOML file")
    ap.add_argument("--replace", action="store_true", help="Replace it if it was added before")
    args = ap.parse_args(argv)
    s = get_settings()
    store = RecipeStore(chores.connect(s.db_file), Path(s.db_file).parent / "recipes")
    try:
        recipe, image = load(args.file)
        card, new = await add(store, Fetcher(), recipe, image, args.file.parent, args.replace)
    except (RecipeError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if not new:
        print(f"“{card['title']}” is already in the recipes. Use --replace to update it.")
        return 0
    picture = "with its picture" if card.get("image") else "without a picture"
    print(f"Added “{card['title']}” ({picture}).")
    if image and not card.get("image"):
        print(f"Couldn't get the picture from {image}; fix `image` and run again with --replace.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
