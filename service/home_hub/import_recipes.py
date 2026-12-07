"""Import every recipe from a WordPress blog into the recipe cards.

Run in the container (as the hub user), once per blog:

    .venv/bin/python -m home_hub.import_recipes https://www.moonlitkitchen.com

Walks the blog's posts through its WordPress API, asks Claude to turn each into
a card (or say it isn't a recipe), and saves every recipe with the post's
featured image. Posts already imported are skipped, so it is safe to re-run.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from . import chores
from .agent import log_usage
from .config import get_settings
from .recipes import (
    USER_AGENT,
    Fetcher,
    RecipeStore,
    _text,
    extract_with_claude,
    first_image,
    page_text,
)

PER_PAGE = 50
WORKERS = 4


async def wordpress_posts(http: httpx.AsyncClient, base: str) -> AsyncIterator[dict]:
    """Every published post. Uses ?rest_route= so it works without pretty permalinks."""
    page = 1
    while True:
        r = await http.get(base.rstrip("/") + "/", params={
            "rest_route": "/wp/v2/posts", "per_page": PER_PAGE, "page": page,
            "_fields": "id,link,title,content,jetpack_featured_media_url"})
        if r.status_code == 400:  # past the last page
            return
        r.raise_for_status()
        posts = r.json()
        if not posts:
            return
        for p in posts:
            yield p
        page += 1


def image_for(post: dict) -> str | None:
    return post.get("jetpack_featured_media_url") or first_image(
        post.get("content", {}).get("rendered", ""), post.get("link", ""))


async def run(base: str, client: Any, model: str, store: RecipeStore, fetcher: Fetcher,
              http: httpx.AsyncClient, on_usage=None, limit: int | None = None,
              log=print) -> dict:
    counts = {"posts": 0, "saved": 0, "not_recipe": 0, "skipped": 0, "failed": 0}
    queue: asyncio.Queue = asyncio.Queue(maxsize=WORKERS * 2)

    async def worker() -> None:
        while (post := await queue.get()) is not None:
            title = _text(post.get("title", {}).get("rendered"))
            try:
                r = await extract_with_claude(client, model,
                                              page_text(post["content"]["rendered"]),
                                              post["link"], title, on_usage)
                if r is None:
                    store.mark_not_recipe(post["link"])
                    counts["not_recipe"] += 1
                else:
                    r.image_url = image_for(post)
                    await store.save(r, "blog", fetcher)
                    counts["saved"] += 1
                    log(f"  saved   {r.title}")
            except Exception as exc:  # noqa: BLE001 - keep going; report at the end
                counts["failed"] += 1
                log(f"  failed  {title}: {exc}")

    workers = [asyncio.create_task(worker()) for _ in range(WORKERS)]
    async for post in wordpress_posts(http, base):
        counts["posts"] += 1
        if store.checked(post["link"]):
            counts["skipped"] += 1
        else:
            await queue.put(post)
        if limit and counts["posts"] >= limit:
            break
    for _ in workers:
        await queue.put(None)
    await asyncio.gather(*workers)
    return counts


async def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("blog", help="Blog address, e.g. https://www.moonlitkitchen.com")
    ap.add_argument("--limit", type=int, help="Only look at the first N posts (try a few first)")
    ap.add_argument("--model", help="Claude model (default: the hub's AGENT_MODEL)")
    args = ap.parse_args(argv)

    s = get_settings()
    if not s.anthropic_api_key:
        print("ANTHROPIC_API_KEY isn't set in .env.", file=sys.stderr)
        return 1
    import anthropic

    model = args.model or s.agent_model
    conn = chores.connect(s.db_file)
    store = RecipeStore(conn, Path(s.db_file).parent / "recipes")
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT},
                                 follow_redirects=True) as http:
        counts = await run(args.blog, anthropic.AsyncAnthropic(api_key=s.anthropic_api_key),
                           model, store, Fetcher(), http,
                           on_usage=lambda u: log_usage(conn, model, u, datetime.now()),
                           limit=args.limit)
    print("Posts checked: {posts} · recipes saved: {saved} · not recipes: {not_recipe} · "
          "already imported: {skipped} · failed: {failed}".format(**counts))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
