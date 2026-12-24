"""Routes for recipe cards. Viewing and saving need no parent session, like lists."""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .recipes import RecipeError, RecipeFinder, RecipeStore

router = APIRouter(prefix="/api/recipes", tags=["recipes"])
IMAGE_NAME = re.compile(r"^[0-9a-f]{16}\.jpg$")


class Find(BaseModel):
    query: str = Field(min_length=1, max_length=500)  # words, or a link to one recipe
    more: bool = False  # carry on with the same topic (scrolling)


class Save(BaseModel):
    id: str = Field(min_length=1, max_length=40)


def _store(request: Request) -> RecipeStore:
    return request.app.state.recipes


def _finder(request: Request) -> RecipeFinder:
    finder = request.app.state.recipe_finder
    if finder is None:
        raise HTTPException(503, "Finding recipes needs the assistant set up (an API key on the hub).")
    return finder


@router.get("")
async def list_recipes(request: Request, q: str = "") -> dict:
    return {"recipes": _store(request).list(q[:200]),
            "can_find": request.app.state.recipe_finder is not None}


@router.get("/images/{name}")
async def image(name: str, request: Request) -> FileResponse:
    if not IMAGE_NAME.match(name):
        raise HTTPException(404)
    path = _store(request).image_dir / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.post("/find")
async def find(body: Find, request: Request) -> dict:
    finder = _finder(request)
    q = body.query.strip()
    try:
        if re.match(r"^https?://", q, re.IGNORECASE):
            return {"results": [await finder.from_link(q)], "more": False}
        return await finder.find_page(q, more=body.more)
    except RecipeError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, "Couldn't search right now. Try again in a moment.") from exc


@router.post("/save", status_code=201)
async def save(body: Save, request: Request) -> dict:
    try:
        return await _finder(request).save(body.id)
    except RecipeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{recipe_id}")
async def get_recipe(recipe_id: int, request: Request) -> dict:
    r = _store(request).get(recipe_id)
    if r is None:
        raise HTTPException(404, "No such recipe")
    return r


@router.delete("/{recipe_id}")
async def delete_recipe(recipe_id: int, request: Request) -> dict:
    if not _store(request).delete(recipe_id):
        raise HTTPException(404, "No such recipe")
    return {"ok": True}
