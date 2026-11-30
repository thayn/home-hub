"""Thin async client for the Home Assistant REST API."""

from datetime import datetime

import httpx


class HomeAssistant:
    def __init__(self, url: str, token: str, client: httpx.AsyncClient | None = None):
        self._client = client or httpx.AsyncClient(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def ping(self) -> bool:
        """True if HA answers and the token is accepted."""
        r = await self._client.get("/api/")
        return r.status_code == 200

    async def calendars(self) -> list[dict]:
        r = await self._client.get("/api/calendars")
        r.raise_for_status()
        return r.json()

    async def events(self, entity_id: str, start: datetime, end: datetime) -> list[dict]:
        r = await self._client.get(
            f"/api/calendars/{entity_id}",
            params={"start": start.isoformat(), "end": end.isoformat()},
        )
        r.raise_for_status()
        return r.json()
