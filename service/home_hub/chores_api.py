"""HTTP routes for the chore engine.

Handlers are ``async`` on purpose: they run on the event loop's single thread,
so SQLite transactions never interleave (the queries are tiny).

Identity: every request names the person acting (the avatar tapped on the hub).
That is identification, not security — parent-only actions check the role, and a
parent PIN can be layered on later without changing these routes.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .chores import ChoreEngine, ChoreError

router = APIRouter(prefix="/api/chores", tags=["chores"])


def _engine(request: Request) -> ChoreEngine:
    eng: ChoreEngine = request.app.state.chores
    eng.refresh(eng.today())  # lazy: closes past days, plans today + tomorrow
    return eng


def _person(request: Request, person: str) -> str:
    if person not in request.app.state.household.people:
        raise HTTPException(404, "Unknown person")
    return person


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ChoreError as exc:
        raise HTTPException(409, str(exc)) from exc


def today_in(tz: str):
    return lambda: datetime.now(ZoneInfo(tz)).date()


class Actor(BaseModel):
    person: str


class NewChore(BaseModel):
    actor: str
    name: str = Field(min_length=1, max_length=80)
    frequency: Literal["recurring", "one_time"]
    assignment: Literal["fixed", "shared", "pool"]
    pay_type: Literal["points", "money"] = "points"
    amount: int = Field(gt=0, le=100_000)  # points, or cents
    weekdays: str = ""  # recurring: Mon=0 … Sun=6, e.g. "01234"
    due_date: date | None = None
    person: str | None = None  # fixed
    members: list[str] = []  # shared


class NewReward(BaseModel):
    actor: str
    name: str = Field(min_length=1, max_length=80)
    cost: int = Field(gt=0, le=100_000)
    available_to: list[str]


class Payout(BaseModel):
    actor: str
    cents: int = Field(gt=0)


def _parent(request: Request, actor: str) -> str:
    p = request.app.state.household.people.get(actor)
    if p is None or p.role != "parent":
        raise HTTPException(403, "A parent needs to do that.")
    return actor


# --------------------------------------------------------------- kid view / day


@router.get("/day/{person}")
async def kid_day(person: str, request: Request, day: date | None = None) -> dict:
    eng = _engine(request)
    return eng.kid_day(_person(request, person), day or eng.today())


@router.post("/assignments/{assignment_id}/done")
async def done(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.mark_done, assignment_id, _person(request, body.person), eng.today())
    return {"ok": True}


@router.post("/assignments/{assignment_id}/undo")
async def undo(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.undo_done, assignment_id, _person(request, body.person))
    return {"ok": True}


@router.post("/assignments/{assignment_id}/claim")
async def claim(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.claim, assignment_id, _person(request, body.person), eng.today())
    return {"ok": True}


# ------------------------------------------------------------------ parents


@router.get("/approvals")
async def approvals(request: Request) -> dict:
    return _engine(request).approvals()


@router.post("/assignments/{assignment_id}/approve")
async def approve(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.approve, assignment_id, _parent(request, body.person))
    return {"ok": True}


@router.post("/assignments/{assignment_id}/reject")
async def reject(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.reject, assignment_id, _parent(request, body.person))
    return {"ok": True}


@router.get("")
async def list_chores(request: Request) -> dict:
    return {"chores": _engine(request).chores()}


@router.post("", status_code=201)
async def create_chore(body: NewChore, request: Request) -> dict:
    eng = _engine(request)
    _parent(request, body.actor)
    cid = _run(
        eng.add_chore, body.name, frequency=body.frequency, assignment=body.assignment,
        amount=body.amount, pay_type=body.pay_type, weekdays=body.weekdays,
        due_date=body.due_date, person=body.person, members=body.members,
    )
    return {"id": cid}


@router.delete("/{chore_id}")
async def delete_chore(chore_id: int, actor: str, request: Request) -> dict:
    eng = _engine(request)
    _parent(request, actor)
    eng.deactivate_chore(chore_id)
    return {"ok": True}


@router.put("/away/{person}/{day}")
async def set_away(person: str, day: date, actor: str, request: Request, away: bool = True) -> dict:
    eng = _engine(request)
    _parent(request, actor)
    eng.set_away(_person(request, person), day, away)
    return {"ok": True}


@router.get("/balances")
async def balances(request: Request) -> dict:
    eng = _engine(request)
    return {k: eng.balances(k) for k in eng.roster.kids}


@router.post("/balances/{person}/payout")
async def payout(person: str, body: Payout, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.pay_out, _person(request, person), body.cents, _parent(request, body.actor))
    return {"ok": True}


# ------------------------------------------------------------------- rewards


@router.get("/rewards")
async def rewards(request: Request, person: str | None = None) -> dict:
    return {"rewards": _engine(request).rewards(person)}


@router.post("/rewards", status_code=201)
async def create_reward(body: NewReward, request: Request) -> dict:
    eng = _engine(request)
    _parent(request, body.actor)
    return {"id": _run(eng.add_reward, body.name, body.cost, body.available_to)}


@router.post("/rewards/{reward_id}/redeem", status_code=201)
async def redeem(reward_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    return {"id": _run(eng.redeem, reward_id, _person(request, body.person))}


@router.post("/redemptions/{redemption_id}/{decision}")
async def decide(redemption_id: int, decision: Literal["approve", "reject"], body: Actor,
           request: Request) -> dict:
    eng = _engine(request)
    _run(eng.decide_redemption, redemption_id, _parent(request, body.person), decision == "approve")
    return {"ok": True}
