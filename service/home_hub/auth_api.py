"""Routes for the parent pattern lock."""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from .auth import AuthError

router = APIRouter(prefix="/api/auth", tags=["auth"])


class Unlock(BaseModel):
    person: str
    pattern: list[int]


class NewPattern(BaseModel):
    pattern: list[int]


@router.get("/parents")
async def parents(request: Request) -> dict:
    """Which parents can unlock (for the pattern pad's 'who are you?' row)."""
    lock = request.app.state.lock
    h = request.app.state.household
    return {"parents": [
        {"id": p, "name": h.people[p].name, "has_pattern": lock.has_pattern(p)}
        for p in lock.parents
    ]}


@router.post("/unlock")
async def unlock(body: Unlock, request: Request) -> dict:
    try:
        token, ttl = request.app.state.lock.unlock(body.person, body.pattern)
    except AuthError as exc:
        raise HTTPException(401, str(exc)) from exc
    return {"token": token, "person": body.person, "expires_in": ttl}


@router.get("/session")
async def session(request: Request,
                  token: str | None = Header(default=None, alias="X-Hub-Session")) -> dict:
    """Is the session still open? (Also keeps it alive.)"""
    return {"person": request.app.state.lock.session(token)}


@router.post("/lock")
async def lock(request: Request,
               token: str | None = Header(default=None, alias="X-Hub-Session")) -> dict:
    if token:
        request.app.state.lock.lock(token)
    return {"ok": True}


@router.put("/pattern")
async def change_pattern(body: NewPattern, request: Request,
                         token: str | None = Header(default=None, alias="X-Hub-Session")) -> dict:
    """An unlocked parent changes their own pattern. First-time setup uses the CLI."""
    person = request.app.state.lock.session(token)
    if person is None:
        raise HTTPException(401, "Draw your current pattern first.")
    try:
        request.app.state.lock.set_pattern(person, body.pattern)
    except AuthError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True}
