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

    # --- To-do lists (AnyList, Bring!, HA shopping list … all appear as todo.*) ---

    async def state(self, entity_id: str) -> dict:
        r = await self._client.get(f"/api/states/{entity_id}")
        r.raise_for_status()
        return r.json()

    async def create_event(self, data: dict) -> None:
        """calendar.create_event: summary plus start/end (date or date-time), optional location."""
        await self._service("calendar", "create_event", data)

    async def _service(self, domain: str, service: str, data: dict, *, response: bool = False):
        path = f"/api/services/{domain}/{service}"
        r = await self._client.post(path + ("?return_response" if response else ""), json=data)
        r.raise_for_status()
        return r.json()

    async def todo_items(self, entity_id: str) -> list[dict]:
        body = await self._service(
            "todo",
            "get_items",
            {"entity_id": entity_id, "status": ["needs_action", "completed"]},
            response=True,
        )
        return body.get("service_response", {}).get(entity_id, {}).get("items", [])

    async def todo_add(self, entity_id: str, name: str) -> None:
        await self._service("todo", "add_item", {"entity_id": entity_id, "item": name})

    async def todo_remove(self, entity_id: str, uid: str) -> None:
        await self._service("todo", "remove_item", {"entity_id": entity_id, "item": uid})

    async def todo_set_done(self, entity_id: str, uid: str, done: bool) -> None:
        await self._service(
            "todo",
            "update_item",
            {"entity_id": entity_id, "item": uid,
             "status": "completed" if done else "needs_action"},
        )
