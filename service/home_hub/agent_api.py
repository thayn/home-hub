"""Routes for the assistant bar."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .agent import Agent, AgentError

router = APIRouter(prefix="/api/agent", tags=["agent"])


class Ask(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    person: str = "family"  # the avatar selected on the screen (identification, not security)
    conversation_id: str | None = None


class Decide(BaseModel):
    conversation_id: str
    action_id: str
    confirm: bool


def _agent(request: Request) -> Agent:
    agent = request.app.state.agent
    if agent is None:
        raise HTTPException(503, "The assistant isn't set up yet (no API key on the hub).")
    return agent


@router.get("/status")
async def status(request: Request) -> dict:
    return {"enabled": request.app.state.agent is not None}


@router.post("")
async def ask(body: Ask, request: Request) -> dict:
    agent = _agent(request)
    try:
        return await agent.ask(body.message, body.person, body.conversation_id)
    except AgentError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, "The assistant couldn't be reached. Try again in a moment.") from exc


@router.post("/confirm")
async def confirm(body: Decide, request: Request) -> dict:
    agent = _agent(request)
    try:
        return await agent.confirm(body.conversation_id, body.action_id, body.confirm)
    except AgentError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/usage")
async def usage(request: Request) -> dict:
    return _agent(request).usage()
