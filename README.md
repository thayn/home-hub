# home-hub

Family home-management hub: a portrait kitchen touchscreen (and later a bathroom
mirror) backed by a Python service on a home server, with Home Assistant as the
data plane and Claude-powered agents as the conversational layer.

## Architecture

```
 Kitchen panel (Android, Fully Kiosk)          Mini PC (Proxmox)
 ┌──────────────────────────────┐             ┌───────────────────────────────┐
 │ browser → http://<svc>:8000/ │ ──LAN──▶    │ LXC: home-hub service (this)  │
 └──────────────────────────────┘             │   FastAPI · web UI · agents   │
                                              │        │ REST / WebSocket     │
                                              │        ▼                      │
                                              │ VM: Home Assistant OS         │
                                              │   calendars · AnyList · voice │
                                              └───────────────────────────────┘
```

- **Home Assistant** owns integrations (Google Calendar, Outlook.com via
  Microsoft Graph, AnyList) and the voice pipeline.
- **This service** owns the family domain model (people, tags, chores, rewards),
  the custom UI, and the agents.
- **Deterministic core, agents at the edges.** Calendars, lists, chores,
  rotation and approvals are plain code. Agents only translate natural language
  into the same API calls, and the system must work with them switched off.

## Layout

| Path | What |
|---|---|
| `service/home_hub/` | FastAPI app, HA client, (later) domain model + agents |
| `web/` | Lightweight kitchen UI (no framework — the panel has 2 GB RAM) |
| `deploy/` | Proxmox container setup |
| `docs/` | Pointers to the spec and design notes |
| `tests/` | pytest |

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # then fill in values — never commit .env
uvicorn home_hub.main:app --reload --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/` for the UI, `/api/health` and `/api/today` for the API.

## Status

Walking skeleton — see `docs/README.md` for the roadmap.
