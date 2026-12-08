"""Routes for the meal plan (dinners). Like lists, no parent session needed."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .meals import MealError, MealPlan

router = APIRouter(prefix="/api/meals", tags=["meals"])


class Dinner(BaseModel):
    recipe_id: int | None = None
    note: str | None = Field(default=None, max_length=80)


def _plan(request: Request) -> MealPlan:
    return request.app.state.meals


def _today(request: Request) -> date:
    return request.app.state.chores.today()


@router.get("")
async def week(
    request: Request,
    start_day: Annotated[date | None, Query(alias="start")] = None,
    days: Annotated[int, Query(ge=1, le=28)] = 7,
) -> dict:
    today = _today(request)
    return {"today": today.isoformat(), "days": _plan(request).days(start_day or today, days)}


@router.get("/tonight")
async def tonight(request: Request) -> dict:
    return _plan(request).tonight(_today(request))


@router.put("/{day}")
async def plan(day: date, body: Dinner, request: Request) -> dict:
    if day < _today(request) - timedelta(days=1):
        raise HTTPException(422, "That day has passed.")
    try:
        return _plan(request).plan(day, body.recipe_id, body.note)
    except MealError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/{day}")
async def clear(day: date, request: Request) -> dict:
    _plan(request).clear(day)
    return {"ok": True}
